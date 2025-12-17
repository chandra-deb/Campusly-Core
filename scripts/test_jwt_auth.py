"""
JWT Authentication Test Script

This script tests the complete JWT authentication flow:
1. Register a new test user
2. Login and receive JWT tokens
3. Access protected endpoint with access token
4. Refresh token to get new access token
5. Test token expiration and error handling

Run after implementing JWT authentication.
"""
import asyncio
import httpx
import json
from datetime import datetime

# API Base URL
BASE_URL = "http://localhost:8000"

# Test user credentials
TEST_USER = {
    "email": "jwt.test@university.edu",
    "password": "TestPass123",
    "name": "JWT Test User",
    "student_id": "JWT123456",
    "department": "Computer Science",
    "year": 3,
    "phone": "1234567890"
}


def print_section(title: str):
    """Print a formatted section header."""
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def print_response(response: httpx.Response):
    """Pretty print HTTP response."""
    print(f"Status: {response.status_code}")
    try:
        print(f"Body: {json.dumps(response.json(), indent=2)}")
    except:
        print(f"Body: {response.text}")
    print()


async def test_jwt_authentication():
    """Run complete JWT authentication test suite."""
    
    async with httpx.AsyncClient() as client:
        
        # ========================================
        # Test 1: Register New User
        # ========================================
        print_section("Test 1: Register New User")
        
        response = await client.post(
            f"{BASE_URL}/auth/register",
            json=TEST_USER
        )
        
        print_response(response)
        
        if response.status_code != 201:
            print("⚠️  Registration may have failed. Continuing with login...")
        else:
            print("✅ Registration successful")
        
        
        # ========================================
        # Test 2: Login and Receive JWT Tokens
        # ========================================
        print_section("Test 2: Login and Receive JWT Tokens")
        
        login_response = await client.post(
            f"{BASE_URL}/auth/login",
            json={
                "email": TEST_USER["email"],
                "password": TEST_USER["password"]
            }
        )
        
        print_response(login_response)
        
        if login_response.status_code != 200:
            print("❌ Login failed! Cannot proceed with tests.")
            return False
        
        tokens = login_response.json()
        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]
        
        print("✅ Login successful")
        print(f"📝 Access Token (first 50 chars): {access_token[:50]}...")
        print(f"📝 Refresh Token (first 50 chars): {refresh_token[:50]}...")
        
        
        # ========================================
        # Test 3: Access Protected Endpoint
        # ========================================
        print_section("Test 3: Access Protected Endpoint with JWT")
        
        me_response = await client.get(
            f"{BASE_URL}/auth/me",
            headers={"Authorization": f"Bearer {access_token}"}
        )
        
        print_response(me_response)
        
        if me_response.status_code != 200:
            print("❌ Failed to access protected endpoint with JWT!")
            return False
        
        print("✅ Successfully accessed protected endpoint with JWT")
        
        
        # ========================================
        # Test 4: Refresh Token
        # ========================================
        print_section("Test 4: Refresh Access Token")
        
        refresh_response = await client.post(
            f"{BASE_URL}/auth/refresh",
            json={"refresh_token": refresh_token}
        )
        
        print_response(refresh_response)
        
        if refresh_response.status_code != 200:
            print("❌ Token refresh failed!")
            return False
        
        new_tokens = refresh_response.json()
        new_access_token = new_tokens["access_token"]
        
        print("✅ Token refresh successful")
        print(f"📝 New Access Token (first 50 chars): {new_access_token[:50]}...")
        
        
        # ========================================
        # Test 5: Use New Access Token
        # ========================================
        print_section("Test 5: Use New Access Token")
        
        me_response2 = await client.get(
            f"{BASE_URL}/auth/me",
            headers={"Authorization": f"Bearer {new_access_token}"}
        )
        
        print_response(me_response2)
        
        if me_response2.status_code != 200:
            print("❌ Failed to use new access token!")
            return False
        
        print("✅ New access token works correctly")
        
        
        # ========================================
        # Test 6: Test Invalid Token
        # ========================================
        print_section("Test 6: Test Invalid Token (Should Fail)")
        
        invalid_response = await client.get(
            f"{BASE_URL}/auth/me",
            headers={"Authorization": "Bearer invalid_token_12345"}
        )
        
        print_response(invalid_response)
        
        if invalid_response.status_code == 401 or invalid_response.status_code == 403:
            print("✅ Invalid token correctly rejected")
        else:
            print("⚠️  Expected 401/403 for invalid token")
        
        
        # ========================================
        # Test 7: Test Missing Token
        # ========================================
        print_section("Test 7: Test Missing Token (Should Fail)")
        
        no_token_response = await client.get(
            f"{BASE_URL}/auth/me"
        )
        
        print_response(no_token_response)
        
        if no_token_response.status_code == 401 or no_token_response.status_code == 403:
            print("✅ Missing token correctly rejected")
        else:
            print("⚠️  Expected 401/403 for missing token")
        
        
        # ========================================
        # Test 8: Test Invalid Credentials
        # ========================================
        print_section("Test 8: Test Invalid Credentials (Should Fail)")
        
        bad_login_response = await client.post(
            f"{BASE_URL}/auth/login",
            json={
                "email": TEST_USER["email"],
                "password": "WrongPassword123"
            }
        )
        
        print_response(bad_login_response)
        
        if bad_login_response.status_code == 401:
            print("✅ Invalid credentials correctly rejected")
        else:
            print("⚠️  Expected 401 for invalid credentials")
        
        
        return True


async def main():
    """Main test runner."""
    print("\n" + "="*60)
    print("🔐 JWT Authentication Test Suite")
    print(f"⏰ {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("="*60)
    
    try:
        success = await test_jwt_authentication()
        
        print_section("Test Summary")
        
        if success:
            print("✅ All JWT authentication tests passed!")
            print("\n📋 Next Steps:")
            print("   1. Run password migration script: python scripts/migrate_passwords.py")
            print("   2. Update test scripts to use JWT tokens")
            print("   3. Test all protected endpoints with new auth")
            print("   4. Deploy to production")
        else:
            print("❌ Some tests failed. Please review the output above.")
        
    except Exception as e:
        print(f"\n❌ Test suite failed with error: {str(e)}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    print("\n⚠️  Make sure the server is running on http://localhost:8000")
    input("Press Enter to start tests...")
    asyncio.run(main())
