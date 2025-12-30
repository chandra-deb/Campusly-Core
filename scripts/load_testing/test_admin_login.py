
import asyncio
import sys
import httpx
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

async def test_login(email, password):
    async with httpx.AsyncClient() as client:
        print(f"Testing login for {email}...")
        resp = await client.post(
            "http://localhost:8000/api/auth/login",
            json={"email": email, "password": password}
        )
        if resp.status_code == 200:
            print(f"✅ Success!")
            return True
        else:
            print(f"❌ Failed: {resp.status_code} {resp.text}")
            return False

async def main():
    if await test_login("admin@admin.com", "admin123"):
        return
    if await test_login("admin@university.edu", "changeme123"):
        return
    if await test_login("bhj@example.com", "tusar123"):
        return

if __name__ == "__main__":
    asyncio.run(main())
