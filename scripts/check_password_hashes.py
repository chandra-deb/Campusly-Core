"""
Diagnostic script to check password hash formats in the database.
"""
import asyncio
import sys
import os
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Change working directory to project root so SQLite path works correctly
os.chdir(str(project_root))

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from app.core.database import engine
from app.models.user import User


async def check_hashes():
    """Check the format of password hashes in the database."""
    
    async with AsyncSession(engine) as session:
        print("🔍 Checking password hash formats...\n")
        
        # Fetch all users
        result = await session.exec(select(User).limit(10))
        users = result.all()
        
        if not users:
            print("❌ No users found in database.")
            return
        
        print(f"📊 Analyzing first {len(users)} users:\n")
        
        for user in users:
            hash_value = user.password_hash
            hash_len = len(hash_value)
            
            # Check hash format
            if hash_value.startswith("$2b$"):
                hash_type = "✅ bcrypt (correct)"
            elif hash_value.startswith("$2a$"):
                hash_type = "⚠️  bcrypt variant ($2a$)"
            elif hash_value.startswith("$2y$"):
                hash_type = "⚠️  bcrypt variant ($2y$)"
            elif len(hash_value) < 30:
                hash_type = "❌ Plaintext or weak hash"
            else:
                hash_type = "❓ Unknown format"
            
            print(f"User: {user.email}")
            print(f"  Length: {hash_len} chars")
            print(f"  Starts: {hash_value[:10]}...")
            print(f"  Type: {hash_type}\n")
        
        # Summary
        bcrypt_count = sum(1 for u in users if u.password_hash.startswith(("$2b$", "$2a$", "$2y$")))
        print(f"\n📈 Summary:")
        print(f"  Bcrypt hashes: {bcrypt_count}/{len(users)}")
        
        if bcrypt_count < len(users):
            print(f"\n⚠️  WARNING: {len(users) - bcrypt_count} users have invalid password hashes!")
            print("  Run: python scripts/migrate_passwords.py")


if __name__ == "__main__":
    asyncio.run(check_hashes())
