import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel import select
from app.models.user import User
from app.models.activity import Activity
from app.core.config import settings

async def main():
    engine = create_async_engine(settings.DATABASE_URL)
    async with AsyncSession(engine) as session:
        user = (await session.exec(select(User).limit(1))).first()
        activity = (await session.exec(select(Activity).limit(1))).first()
        
        if not user:
            print("No user found")
            return
        if not activity:
            print("No activity found")
            return
            
        print(f"User: {user.email}")
        print(f"Activity ID: {activity.id}")

asyncio.run(main())
