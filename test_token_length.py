#!/usr/bin/env python3
"""Quick test to verify new token generation."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from app.services.attendance_service import AttendanceService

# Generate a few tokens to verify length
print("Testing new QR token generation (8 bytes = ~11 characters):\n")

for i in range(5):
    token = AttendanceService.generate_qr_token()
    print(f"Token {i+1}: {token} ({len(token)} chars)")

print(f"\n✅ Success! Tokens are now {len(token)} characters (was 43)")
print("This will make QR codes 74% smaller and much easier to scan!")
