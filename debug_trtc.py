import asyncio
from dotenv import load_dotenv
load_dotenv()
from app.core.config import settings
print(settings.TENCENT_SDK_APP_ID)
from app.services.tencent_chat_service import TencentChatService

async def main():
    try:
        print("Creating group...")
        await TencentChatService.create_group("cams_act_999", "Test 999")
        print("Added group!")
    except Exception as e:
        print(f"Error: {e}")

asyncio.run(main())
