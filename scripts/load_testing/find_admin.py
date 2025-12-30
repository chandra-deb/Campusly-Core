
import asyncio
import sys
from pathlib import Path
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.core.database import engine
from app.models.user import User
from app.models.enums import UserType

async def find_admin():
    async with AsyncSession(engine) as session:
        print("Finding admins...")
        stmt = select(User).where(User.user_type == UserType.ADMIN)
        result = await session.exec(stmt)
        users = result.all()
        for u in users:
            print(f"Admin: {u.email} (Name: {u.name})")

if __name__ == "__main__":
    asyncio.run(find_admin())
