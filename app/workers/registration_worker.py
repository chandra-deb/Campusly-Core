"""
Registration Worker - Consumes registration events from Redis Stream.

This worker processes registration requests that were queued via the
POST /api/activities/{activity_id}/register endpoint.

**How to run:**
    python -m app.workers.registration_worker

**What it does:**
1. Reads messages from Redis Stream (cams:registration:events)
2. Calls RegistrationService.save_atomic_registration for each request
3. Handles duplicate messages gracefully (idempotency)
4. Handles errors gracefully (logs failures)

**Concurrency:**
- Runs as a consumer group for horizontal scaling
- Multiple workers can run in parallel
- Messages are processed at least once, with idempotent persistence
"""
import asyncio
import json
import logging
import sys
import signal
from datetime import datetime, timezone
import redis.asyncio as redis
from sqlmodel.ext.asyncio.session import AsyncSession


from app.core.config import settings
from app.core.database import async_session_maker, init_db, close_db
from app.services.registration_service import AtomicSaveOutcome, RegistrationService


# Worker configuration
CONSUMER_GROUP = "registration_workers"
CONSUMER_NAME = f"worker_{datetime.now(timezone.utc).timestamp()}"
STREAM_KEY = settings.REDIS_REGISTRATION_STREAM
PENDING_KEY_PREFIX = settings.REDIS_PENDING_KEY_PREFIX
BATCH_SIZE = 10  # Process up to 10 messages at a time
BLOCK_MS = 5000  # Block for 5 seconds waiting for new messages

# Graceful shutdown flag
shutdown_requested = False


def signal_handler(signum, frame):
    """Handle shutdown signals gracefully."""
    global shutdown_requested
    print(f"\n⚠️  Received signal {signum}. Shutting down gracefully...")
    shutdown_requested = True


async def create_consumer_group(redis_client: redis.Redis):
    """
    Create the consumer group if it doesn't exist.
    """
    try:
        # Try to create group (starting from beginning of stream)
        await redis_client.xgroup_create(STREAM_KEY, CONSUMER_GROUP, id="0", mkstream=True)
        print(f"✅ Created consumer group '{CONSUMER_GROUP}'")
    except redis.ResponseError as e:
        # Group already exists - that's fine
        if "BUSYGROUP" in str(e):
            print(f"ℹ️  Consumer group '{CONSUMER_GROUP}' already exists")
        else:
            raise


async def process_message(redis_client, message_id, fields):
    """Acknowledge only durable success/duplicate or a permanent rejection.

    Exceptions leave the event in the group's pending list for bounded reclaim.
    """
    try:
        payload = json.loads(fields.get("payload", ""))
        activity_id, student_id = int(payload["activity_id"]), int(payload["student_id"])
        # Validate the event envelope separately from retryable persistence.
        int(payload["registered_at_sec"])
        payload["status"]
    except (ValueError, TypeError, KeyError):
        logging.getLogger(__name__).exception("Malformed registration event: id=%s", message_id)
        await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)
        return
    participants_key = f"activity:{activity_id}:participants"
    receipt_json = await redis_client.hget(participants_key, str(student_id))
    if receipt_json:
        receipt = json.loads(receipt_json)
        if receipt.get("status") in ("WITHDRAWN", "CANCELLED", "LEFT_WAITLIST", "WAITLIST_CANCELLED"):
            payload["status"] = receipt["status"]
    async with async_session_maker() as session:
        outcome = await RegistrationService.save_atomic_registration_outcome(session, payload)
    if outcome == AtomicSaveOutcome.OTHER_ROLE_CONFLICT:
        # Rare cross-role race against a sibling (TEAM/APPLY/WALK_IN/INDIVIDUAL):
        # remove receipt cleanly (HDEL + DECR) with NO permanent CANCELLED tombstone
        # so role switching remains possible after withdrawing from the sibling.
        await redis_client.eval("""
            local raw = redis.call('HGET', KEYS[1], ARGV[1])
            if raw then
                local receipt = cjson.decode(raw)
                if receipt.status == 'REGISTERED' or receipt.status == 'WAITLIST' or receipt.status == 'PENDING_PRIORITY' then
                    redis.call('HDEL', KEYS[1], ARGV[1])
                    redis.call('DECR', KEYS[2])
                end
            end
            return 1
        """, 2, participants_key, f"activity:{activity_id}:count", str(student_id))
        logging.getLogger(__name__).warning(
            "Rolled back cross-role conflict registration event (no tombstone): id=%s",
            message_id,
        )
    elif not outcome:
        # Permanent invalidity (e.g. a block already in force at acceptance).
        # Keep a tombstone so a retry cannot create a fresh application.
        await redis_client.eval("""
            local raw = redis.call('HGET', KEYS[1], ARGV[1])
            if raw then
                local receipt = cjson.decode(raw)
                if receipt.status == 'REGISTERED' or receipt.status == 'WAITLIST' or receipt.status == 'PENDING_PRIORITY' then
                    receipt.status = 'CANCELLED'
                    receipt.rejection_reason = 'Persistence validation rejected application'
                    redis.call('HSET', KEYS[1], ARGV[1], cjson.encode(receipt))
                    redis.call('DECR', KEYS[2])
                end
            end
            return 1
        """, 2, participants_key, f"activity:{activity_id}:count", str(student_id))
        logging.getLogger(__name__).warning("Permanently rejected registration event: id=%s", message_id)
    await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)


async def recover_pending(redis_client, cursor="0-0"):
    """One bounded reclaim page per loop, including abandoned consumers."""
    result = await redis_client.xautoclaim(
        STREAM_KEY, CONSUMER_GROUP, CONSUMER_NAME, min_idle_time=30_000,
        start_id=cursor, count=BATCH_SIZE)
    return result[0], result[1]


async def run_worker():
    """
    Main worker loop.
    Reads from Redis Stream and processes registration requests.
    """
    global shutdown_requested
    
    # Initialize connections
    print("🚀 Starting registration worker...")
    await init_db()
    print("✅ Database initialized")
    
    redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    print(f"✅ Connected to Redis at {settings.REDIS_URL}")
    
    # Create consumer group
    await create_consumer_group(redis_client)
    
    print(f"👂 Listening for registration events on stream '{STREAM_KEY}'...")
    print(f"   Consumer: {CONSUMER_NAME}")
    print(f"   Group: {CONSUMER_GROUP}")
    print("   Press Ctrl+C to stop\n")
    
    reclaim_cursor = "0-0"
    while not shutdown_requested:
        try:
            reclaim_cursor, recovered = await recover_pending(redis_client, reclaim_cursor)
            messages = await redis_client.xreadgroup(
                groupname=CONSUMER_GROUP, consumername=CONSUMER_NAME,
                streams={STREAM_KEY: ">"}, count=BATCH_SIZE, block=BLOCK_MS)
            batches = [recovered] + [batch for _, batch in messages]
            for batch in batches:
                for message_id, fields in batch:
                    try:
                        await process_message(redis_client, message_id, fields)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logging.getLogger(__name__).exception(
                            "Registration persistence failed; retained for retry: id=%s", message_id)
        except asyncio.CancelledError:
            break
        except Exception:
            logging.getLogger(__name__).exception("Registration worker loop failed")
            await asyncio.sleep(1)

    # Cleanup
    print("\n🧹 Cleaning up...")
    await redis_client.close()
    await close_db()
    print("✅ Worker shutdown complete")


def main():
    """
    Entry point for the worker.
    """
    # Register signal handlers for graceful shutdown
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Run the async worker
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        print("\n⚠️  Worker interrupted")
        sys.exit(0)


if __name__ == "__main__":
    main()
