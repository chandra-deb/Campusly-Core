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
- Each message is processed exactly once
"""
import asyncio
import json
import sys
import signal
from datetime import datetime, timezone
import redis.asyncio as redis
from sqlmodel.ext.asyncio.session import AsyncSession


from app.core.config import settings
from app.core.database import async_session_maker, init_db, close_db
from app.services.registration_service import RegistrationService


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
    
    # Main event loop
    while not shutdown_requested:
        try:
            # Read new messages from stream
            # XREADGROUP returns: [[stream_name, [(message_id, {field: value})]]]
            messages = await redis_client.xreadgroup(
                groupname=CONSUMER_GROUP,
                consumername=CONSUMER_NAME,
                streams={STREAM_KEY: ">"},  # ">" means only new messages
                count=BATCH_SIZE,
                block=BLOCK_MS
            )
            
            if not messages:
                # No new messages (timeout) - continue loop
                continue
            
            # Process each message
            for stream_name, message_list in messages:
                for message_id, fields in message_list:
                    
                    # Print raw stream data
                    print(f"\n📦 Raw stream data:")
                    print(f"   Stream: {stream_name}")
                    print(f"   Message ID: {message_id}")
                    print(f"   Fields: {fields}")

                    # Extract data from message
                    # The new format sends a single 'payload' field which is a JSON string
                    payload_json = fields.get("payload")
                    if not payload_json:
                        print(f"⚠️  Skipping message {message_id}: No payload field found")
                        await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)
                        continue
                    
                    payload = json.loads(payload_json)
                    activity_id = int(payload["activity_id"])
                    student_id = int(payload["student_id"])
                    
                    # ---------------------------------------------------------
                    # CHECK-AND-MUTATE (Race Condition Fix)
                    # ---------------------------------------------------------
                    # Check if the status has changed in Redis since the event was queued.
                    # This handles the "Fast Path" where a user withdraws before the worker runs.
                    participants_key = f"activity:{activity_id}:participants"
                    current_receipt_json = await redis_client.hget(participants_key, str(student_id))
                    
                    if current_receipt_json:
                        current_receipt = json.loads(current_receipt_json)
                        current_status = current_receipt.get("status")
                        original_status = payload.get("status")
                        
                        if current_status and current_status != original_status:
                            print(f"ℹ️  Status changed for {student_id}: {original_status} -> {current_status}")
                            
                            # CONTEXT-AWARE MAPPING:
                            # If original intent was WAITLIST, and now CANCELLED, it means "Left Waitlist"
                            if original_status == "WAITLIST" and current_status == "CANCELLED":
                                payload["status"] = "WAITLIST_CANCELLED"
                            else:
                                # Standard mapping (e.g. REGISTERED -> WITHDRAWN)
                                payload["status"] = current_status

                    # Calculate age from the captured microsecond time
                    timestamp = float(payload["registered_at_sec"]) + (float(payload["registered_at_micro"]) / 1_000_000)
                    age_seconds = datetime.now(timezone.utc).timestamp() - timestamp
                    
                    print(f"🔄 Processing atomic registration (age: {age_seconds:.1f}s, ticket: {payload.get('ticket_number')}, status: {payload.get('status')})")
                    
                    # Process in a database transaction
                    async with async_session_maker() as session:
                        success = await RegistrationService.save_atomic_registration(
                            session=session,
                            payload=payload
                        )
                        
                        # Acknowledge the message in both cases
                        await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)
                        
                        if not success:
                            # If saving failed (e.g. DB full), remove from Redis hash
                            # and decrement the count to correct the drift.
                            participants_key = f"activity:{activity_id}:participants"
                            count_key = f"activity:{activity_id}:count"
                            
                            await redis_client.hdel(participants_key, str(student_id))
                            await redis_client.decr(count_key)
                            
                            print(f"⚠️  Registration for {student_id} ignored/failed (likely DB full). Corrected Redis count.")
                        else:
                            print(f"✅ Registration for {student_id} synced to DB.")
        
        except asyncio.CancelledError:
            print("⚠️  Worker task cancelled")
            break
        
        except Exception as e:
            print(f"❌ Unexpected error in worker loop: {e}")
            await asyncio.sleep(1)  # Brief pause before retrying
    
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
