"""SendCloud connectivity test script.

Usage:
    source .venv/bin/activate
    python scripts/test_sendcloud.py --to your_email@example.com
"""

import argparse
import asyncio

from app.services.email_service import _send_email


async def main() -> int:
    parser = argparse.ArgumentParser(description="Test SendCloud email sending")
    parser.add_argument("--to", required=True, help="Recipient email address")
    args = parser.parse_args()

    ok = await _send_email(
        to=args.to,
        subject="CAMS SendCloud Test",
        html_content="<h3>SendCloud connected ✅</h3><p>Your CAMS email integration is working.</p>",
    )

    if ok:
        print("SUCCESS: Email send request accepted by SendCloud")
        return 0

    print("FAILED: Could not send email via SendCloud")
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
