#!/usr/bin/env python3
"""Reset all student user passwords to a known default (for testing).

This script will set the `password_hash` for every `User` who has a `Student`
profile to a bcrypt hash of the provided plain password.

Usage:
  python reset_all_student_passwords.py --password "password123"
"""
import argparse
import asyncio
import sys
import os
from pathlib import Path

# Ensure project root on path and correct cwd so config/.env resolve properly
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))
os.chdir(project_root)

from app.core.database import async_session_maker
from app.core.security import hash_password
from sqlmodel import select
from app.models.user import User
from app.models.student import Student


async def reset_passwords(default_password: str, dry_run: bool = False):
    hashed = hash_password(default_password)
    async with async_session_maker() as session:
        # Find all users that have an associated Student record
        statement = select(User).join(Student)
        result = await session.exec(statement)
        users = result.all()

        print(f"Found {len(users)} student users to update.")

        if dry_run:
            print("Dry run: would update the following user IDs/emails:")
            for u in users:
                print(f" - {u.id}  {u.email}")
            return

        for u in users:
            u.password_hash = hashed
            session.add(u)

        await session.commit()
        print(f"Updated {len(users)} users' password_hash to the provided default.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Reset all student passwords to a known default (for testing)")
    parser.add_argument("--password", required=True, help="Plain password to set for all student users")
    parser.add_argument("--dry-run", action="store_true", help="Show which users would be updated without writing")

    args = parser.parse_args()

    asyncio.run(reset_passwords(args.password, args.dry_run))
