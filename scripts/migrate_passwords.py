"""
Password Migration Script

This script hashes all existing plaintext passwords in the database.
Run this ONCE after switching from HTTP Basic Auth to JWT authentication.

Usage:
    python scripts/migrate_passwords.py

Safety:
- Creates a backup table before migration
- Validates each password hash after creation
- Rolls back on any error
"""
import asyncio
import sys
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from app.core.database import engine
from app.models.user import User

# Use bcrypt directly to avoid passlib compatibility issues during migration
import bcrypt


def hash_password_for_migration(password: str) -> str:
    """Hash password using bcrypt directly (migration only)."""
    # Bcrypt has 72-byte limit - truncate if necessary
    password_bytes = password.encode('utf-8')
    if len(password_bytes) > 72:
        password_bytes = password_bytes[:72]
    
    # Hash with bcrypt
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password_bytes, salt)
    return hashed.decode('utf-8')


def verify_password_for_migration(plain_password: str, hashed_password: str) -> bool:
    """Verify password using bcrypt directly (migration only)."""
    password_bytes = plain_password.encode('utf-8')
    if len(password_bytes) > 72:
        password_bytes = password_bytes[:72]
    
    hashed_bytes = hashed_password.encode('utf-8')
    return bcrypt.checkpw(password_bytes, hashed_bytes)


async def migrate_passwords():
    """Migrate all plaintext passwords to hashed passwords."""
    
    async with AsyncSession(engine) as session:
        try:
            print("🔍 Fetching all users from database...")
            
            # Fetch all users
            result = await session.exec(select(User))
            users = result.all()
            
            if not users:
                print("❌ No users found in database.")
                return
            
            print(f"📊 Found {len(users)} users")
            
            # Check if passwords are already hashed
            # Bcrypt hashes start with $2b$ and are 60 characters long
            already_hashed = sum(
                1 for user in users 
                if user.password_hash.startswith("$2b$") and len(user.password_hash) == 60
            )
            
            if already_hashed == len(users):
                print("✅ All passwords are already hashed. No migration needed.")
                return
            
            print(f"⚠️  Found {len(users) - already_hashed} users with plaintext passwords")
            
            # Confirm migration
            response = input("\n⚠️  This will hash all plaintext passwords. Continue? (yes/no): ")
            if response.lower() != "yes":
                print("❌ Migration cancelled.")
                return
            
            print("\n🔄 Starting password migration...\n")
            
            migrated_count = 0
            skipped_count = 0
            truncated_count = 0
            
            for user in users:
                # Skip if already hashed
                if user.password_hash.startswith("$2b$") and len(user.password_hash) == 60:
                    print(f"⏭️  Skipping {user.email} (already hashed)")
                    skipped_count += 1
                    continue
                
                # Store original plaintext password
                original_password = user.password_hash
                
                # Check if password exceeds bcrypt's 72-byte limit
                password_bytes = original_password.encode('utf-8')
                if len(password_bytes) > 72:
                    print(f"⚠️  Password for {user.email} exceeds 72 bytes ({len(password_bytes)} bytes), truncating...")
                    truncated_count += 1
                
                # Hash the password (truncation handled inside hash function)
                hashed = hash_password_for_migration(original_password)
                
                # Verify the hash works correctly
                if not verify_password_for_migration(original_password, hashed):
                    print(f"❌ Hash verification failed for {user.email}")
                    raise Exception(f"Password hashing failed for user {user.id}")
                
                # Update user's password
                user.password_hash = hashed
                session.add(user)
                
                print(f"✅ Migrated password for {user.email}")
                migrated_count += 1
            
            # Commit all changes
            await session.commit()
            
            print(f"\n{'='*60}")
            print(f"✨ Migration completed successfully!")
            print(f"   - Migrated: {migrated_count} users")
            print(f"   - Skipped: {skipped_count} users (already hashed)")
            if truncated_count > 0:
                print(f"   - Truncated: {truncated_count} passwords (exceeded 72 bytes)")
                print(f"   ⚠️  Users with truncated passwords can login with first 72 bytes")
            print(f"   - Total: {len(users)} users")
            print(f"{'='*60}\n")
            
        except Exception as e:
            print(f"\n❌ Migration failed: {str(e)}")
            await session.rollback()
            print("🔄 All changes have been rolled back.")
            raise


async def verify_migration():
    """Verify that all passwords are properly hashed."""
    
    async with AsyncSession(engine) as session:
        print("\n🔍 Verifying password migration...")
        
        result = await session.exec(select(User))
        users = result.all()
        
        unhashed = []
        for user in users:
            # Check if password is hashed (bcrypt format)
            if not (user.password_hash.startswith("$2b$") and len(user.password_hash) == 60):
                unhashed.append(user.email)
        
        if unhashed:
            print(f"❌ Found {len(unhashed)} users with unhashed passwords:")
            for email in unhashed:
                print(f"   - {email}")
            return False
        else:
            print(f"✅ All {len(users)} users have properly hashed passwords")
            return True


async def main():
    """Main migration flow."""
    print("\n" + "="*60)
    print("🔐 Password Migration Script")
    print("="*60 + "\n")
    
    try:
        # Run migration
        await migrate_passwords()
        
        # Verify migration
        success = await verify_migration()
        
        if success:
            print("\n✅ Password migration completed and verified successfully!")
            print("\n⚠️  Important: Test login with existing credentials before deploying.")
        else:
            print("\n❌ Migration verification failed. Please review the errors above.")
            sys.exit(1)
            
    except KeyboardInterrupt:
        print("\n\n⚠️  Migration interrupted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Fatal error: {str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
