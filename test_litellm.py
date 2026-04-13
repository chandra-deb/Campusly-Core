import os
import litellm
from litellm import completion
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("OPENAI_API_KEY", "")
print(f"Loaded Key: {api_key[:15]}... (Length: {len(api_key)})")

print("\n--- Testing Model 'openai/gpt-5.4-nano' ---")
try:
    response = completion(
        model="openai/gpt-5.4-nano",
        messages=[{"role": "user", "content": "Are you there? Reply with YES."}],
        timeout=15
    )
    print("✅ SUCCESS!")
    print(response.choices[0].message.content)
except Exception as e:
    print("❌ FAILED:", e)

print("\n--- Testing Standard Model 'gpt-4o-mini' ---")
try:
    response2 = completion(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Are you there? Reply with YES."}],
        timeout=15
    )
    print("✅ SUCCESS!")
    print(response2.choices[0].message.content)
except Exception as e:
    print("❌ FAILED:", e)
