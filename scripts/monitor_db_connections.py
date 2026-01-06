"""
Monitor PostgreSQL connection usage in real-time.
Run this during peak attendance scanning to track connection pool health.
"""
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
        
        print("\n" + "="*60)
        print("PostgreSQL Connection Status")
        print("="*60)
        
        total = 0
        for state, count, max_duration in rows:
            total += count
            duration_str = f"{max_duration:.1f}s" if max_duration else "N/A"
            print(f"{state or 'idle':20} | Count: {count:3} | Max Duration: {duration_str}")
        
        print("-"*60)
        print(f"{'TOTAL':20} | Count: {total:3}")
        print("="*60 + "\n")
        
        # Check pool status from SQLAlchemy
        pool = engine.pool
        print("SQLAlchemy Connection Pool Status:")
        print(f"  Size (persistent): {pool.size()}")
        print(f"  Checked out: {pool.checkedout()}")
        print(f"  Overflow: {pool.overflow()}")
        print(f"  Checked in (available): {pool.checkedin()}")
        print("="*60 + "\n")


async def continuous_monitor(interval_seconds: int = 5):
    """Monitor connections continuously."""
    try:
        while True:
            await monitor_connections()
            await asyncio.sleep(interval_seconds)
    except KeyboardInterrupt:
        print("\nMonitoring stopped.")


if __name__ == "__main__":
    print("Starting connection monitor (Ctrl+C to stop)...")
    asyncio.run(continuous_monitor(interval_seconds=5))
