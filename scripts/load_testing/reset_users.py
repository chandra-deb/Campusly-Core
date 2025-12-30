
import asyncio
import sys
from pathlib import Path
from sqlmodel import delete
from sqlmodel.ext.asyncio.session import AsyncSession

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.core.database import engine
from app.models.user import User

async def reset():
    async with AsyncSession(engine) as session:
        print("Deleting loadtest users...")
        stmt = delete(User).where(User.email.like('loadtest%'))
        await session.exec(stmt)
        await session.commit()
        print("Done.")

if __name__ == "__main__":
    asyncio.run(reset())
