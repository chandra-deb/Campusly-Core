
import asyncio
import uuid
import json
import httpx
import sys
import os
import argparse
from pathlib import Path
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.core.database import engine
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType

# Constants
DEFAULT_NUM_USERS = 210
USER_EMAIL_PREFIX = "loadtest"
PASSWORD = "password123"

# Import hash_password here to generate correct hash
from app.core.security import hash_password
PASSWORD_HASH = hash_password(PASSWORD)

API_URL = "http://localhost:8000/api"
TOKEN_FILE = "scripts/load_testing/tokens.json"

async def create_users(num_users):
    async with AsyncSession(engine) as session:
        print(f"Checking for existing load test users...")
        stmt = select(User).where(User.email.like(f"{USER_EMAIL_PREFIX}%"))
        result = await session.exec(stmt)
        existing_users = result.all()
        
        if len(existing_users) >= num_users:
            print(f"Found {len(existing_users)} existing load test users. Skipping creation.")
            return existing_users[:num_users]
        
        users_to_create = num_users - len(existing_users)
        print(f"Creating {users_to_create} new load test users...")
        
        new_users = []
        start_idx = len(existing_users)
        for i in range(start_idx, num_users):
            user_id = str(uuid.uuid4())
            email = f"{USER_EMAIL_PREFIX}_{i}@example.com"
            user = User(
                id=user_id,
                email=email,
                password_hash=PASSWORD_HASH,
                name=f"LoadTest User {i}",
                user_type=UserType.STUDENT
            )
            student = Student(
                user_id=user_id,
                student_id=f"LT-{i:05d}",
                department="Load Testing",
                year=1
            )
            session.add(user)
            session.add(student)
            new_users.append(user)
            
            if i % 50 == 0:
                await session.flush()
        
        await session.commit()
        print(f"Successfully created {users_to_create} users.")
        
        # Fetch all, excluding the admin/pres if they happen to match the prefix (though they shouldn't with current naming)
        # Actually, let's just stick to the prefix pattern strictly
        stmt = select(User).where(User.email.like(f"{USER_EMAIL_PREFIX}_%"))
        result = await session.exec(stmt)
        return result.all()

async def get_tokens(users):
    print(f"Obtaining JWT tokens for {len(users)} users...")
    tokens = []
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        # We do this in smaller chunks to avoid overwhelming the server during hashing
        chunk_size = 20
        for i in range(0, len(users), chunk_size):
            chunk = users[i:i+chunk_size]
            tasks = []
            for user in chunk:
                tasks.append(client.post(
                    f"{API_URL}/auth/login",
                    json={"email": user.email, "password": PASSWORD}
                ))
            
            responses = await asyncio.gather(*tasks)
            for j, resp in enumerate(responses):
                if resp.status_code == 200:
                    data = resp.json()
                    tokens.append({
                        "email": chunk[j].email,
                        "access_token": data["access_token"]
                    })
                else:
                    print(f"Failed to login user {chunk[j].email}: {resp.status_code} {resp.text}")
            
            print(f"Progress: {len(tokens)}/{len(users)} tokens obtained")
            
    with open(TOKEN_FILE, "w") as f:
        json.dump(tokens, f, indent=2)
    print(f"Saved {len(tokens)} tokens to {TOKEN_FILE}")

async def main():
    parser = argparse.ArgumentParser(description="Prepare data for load testing")
    parser.add_argument("--count", type=int, help="Number of users to create/load")
    args = parser.parse_args()

    count = args.count
    if count is None:
        try:
            print("\n--- 🛠️  Data Preparation ---")
            val = input(f"Enter number of students to prepare [{DEFAULT_NUM_USERS}]: ").strip()
            count = int(val) if val else DEFAULT_NUM_USERS
        except ValueError:
            print("Invalid input. Using default.")
            count = DEFAULT_NUM_USERS

    try:
        users = await create_users(count)
        await get_tokens(users)
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(main())
