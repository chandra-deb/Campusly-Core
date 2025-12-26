"""
Registration Worker - Consumes registration events from Redis Stream.

This worker processes registration requests that were queued via the
POST /api/activities/{activity_id}/register endpoint.

**How to run:**
    python -m app.workers.registration_worker

**What it does:**
1. Reads messages from Redis Stream (cams:registration:events)
2. Calls RegistrationService.register_for_activity for each request
3. Deletes the "pending" key in Redis after processing
4. Handles errors gracefully (logs failures, pending key auto-expires)

**Concurrency:**
- Runs as a consumer group for horizontal scaling
- Multiple workers can run in parallel
- Each message is processed exactly once
"""
import asyncio
import sys
import signal
from datetime import datetime, timezone
import redis.asyncio as redis
from sqlmodel.ext.asyncio.session import AsyncSession


from app.core.config import settings
from app.core.database import async_session_maker, init_db, close_db
from app.services.registration_service import RegistrationService
from app.exceptions import ValidationError, NotFoundError, ConflictError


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


async def process_registration(
    redis_client: redis.Redis,
    session: AsyncSession,
    message_id: str,
    activity_id: int,
    student_id: int
):
    """
    Process a single registration request.
    
    Args:
        redis_client: Redis connection
        session: Database session
        message_id: Redis stream message ID
        activity_id: Activity to register for
        student_id: Student requesting registration
    """
    pending_key = f"{PENDING_KEY_PREFIX}:{activity_id}:{student_id}"
    
    try:
        # Call the service layer (which handles all business logic)
        result = await RegistrationService.register_for_activity(
            session=session,
            activity_id=activity_id,
            student_id=student_id
        )
        
        # Success - log the result
        if result.is_registered:
            print(f"✅ Student {student_id} registered for activity {activity_id}")
        else:
            print(f"📋 Student {student_id} added to waitlist for activity {activity_id} (position {result.waitlist_entry.position if result.waitlist_entry else 'unknown'})")
        
    except ConflictError as e:
        # Already registered - log and continue
        print(f"⚠️  Conflict: {e.message} (activity={activity_id}, student={student_id})")
    
    except ValidationError as e:
        # Validation failed (closed, withdrawn, etc) - log and continue
        print(f"⚠️  Validation: {e.message} (activity={activity_id}, student={student_id})")
    
    except NotFoundError as e:
        # Activity not found - log error
        print(f"❌ Not Found: {e.message} (activity={activity_id}, student={student_id})")
    
    except Exception as e:
        # Unexpected error - log and continue
        print(f"❌ Error processing registration: {e} (activity={activity_id}, student={student_id})")
    
    finally:
        # Always delete the pending key so frontend knows we're done
        await redis_client.delete(pending_key)
        
        # Acknowledge the message
        await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)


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
                        if success:
                            # Acknowledge the message only after DB commit
                            await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, message_id)
                            # Also delete the receipt? No, keep it for the TTL (10 mins) 
                            # so GET /status remains fast.
        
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
