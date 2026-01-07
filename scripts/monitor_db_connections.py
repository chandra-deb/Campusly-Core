
"""
Monitor PostgreSQL connection usage in real-time.
Run this during peak attendance scanning to track connection pool health.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import asyncio
from sqlalchemy import text
from app.core.database import engine



async def monitor_connections():
    """Query PostgreSQL to see active connections."""
    query = text("""
        SELECT 
            state,
            COUNT(*) as count,
            MAX(EXTRACT(EPOCH FROM (NOW() - state_change))) as max_duration_sec
        FROM pg_stat_activity
        WHERE datname = current_database()
        GROUP BY state
        ORDER BY count DESC;
    """)
    async with engine.connect() as conn:
        result = await conn.execute(query)
        rows = result.fetchall()
        
        print("\n" + "="*60, flush=True)
        print("PostgreSQL Connection Status", flush=True)
        print("="*60, flush=True)
        
        total = 0
        for state, count, max_duration in rows:
            total += count
            duration_str = f"{max_duration:.1f}s" if max_duration else "N/A"
            print(f"{state or 'idle':20} | Count: {count:3} | Max Duration: {duration_str}", flush=True)
        
        print("-"*60, flush=True)
        print(f"{'TOTAL':20} | Count: {total:3}", flush=True)
        print("="*60 + "\n", flush=True)
        
        # Check pool status from SQLAlchemy
        pool = engine.pool
        print("SQLAlchemy Connection Pool Status:", flush=True)
        print(f"  Size (persistent): {pool.size()}", flush=True)
        print(f"  Checked out: {pool.checkedout()}", flush=True)
        print(f"  Overflow: {pool.overflow()}", flush=True)
        print(f"  Checked in (available): {pool.checkedin()}", flush=True)
        print("="*60 + "\n", flush=True)



async def continuous_monitor(interval_seconds: int = 5):
    """Monitor connections continuously."""
    try:
        while True:
            await monitor_connections()
            await asyncio.sleep(interval_seconds)
    except KeyboardInterrupt:
        print("\nMonitoring stopped.", flush=True)


if __name__ == "__main__":
    # Default interval: 5 seconds
    import argparse
    parser = argparse.ArgumentParser(description="Monitor DB connections.")
    parser.add_argument("--interval", type=int, default=5, help="Interval in seconds between checks.")
    args = parser.parse_args()
    asyncio.run(continuous_monitor(args.interval))


if __name__ == "__main__":
    print("Starting connection monitor (Ctrl+C to stop)...")
    asyncio.run(continuous_monitor(interval_seconds=5))
