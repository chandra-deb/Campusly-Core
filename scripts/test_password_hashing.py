"""
Test script to verify password hashing works correctly.
"""
import sys
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.core.security import hash_password, verify_password


def test_password_hashing():
    """Test password hashing and verification."""
    
    print("🔐 Testing Password Hashing\n")
    
    # Test normal password
    test_cases = [
        ("password123", "Normal password"),
        ("VeryLongPassword123456789", "Long password"),
        ("短密码123", "Password with unicode"),
        ("a" * 72, "Exactly 72 chars"),
        ("a" * 100, "Over 72 chars (will be truncated)"),
    ]
    
    for password, description in test_cases:
        print(f"Testing: {description}")
        print(f"  Input: {password[:30]}{'...' if len(password) > 30 else ''}")
        print(f"  Length: {len(password)} chars, {len(password.encode('utf-8'))} bytes")
        
        try:
            # Hash the password
            hashed = hash_password(password)
            print(f"  Hash: {hashed[:30]}...")
            print(f"  Hash length: {len(hashed)}")
            
            # Verify correct password
            is_valid = verify_password(password, hashed)
            print(f"  Verification: {'✅ PASS' if is_valid else '❌ FAIL'}")
            
            # Verify wrong password
            is_invalid = verify_password("wrongpassword", hashed)
            print(f"  Wrong password: {'✅ PASS (rejected)' if not is_invalid else '❌ FAIL (accepted)'}")
            
        except Exception as e:
            print(f"  ❌ Error: {e}")
        
        print()
    
    print("\n✅ Password hashing tests completed!")


if __name__ == "__main__":
    test_password_hashing()
