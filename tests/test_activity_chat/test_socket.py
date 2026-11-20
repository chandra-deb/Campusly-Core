"""Both the accepted and denied subscriptions run against real loopback services."""
import subprocess

def test_fastapi_socket():
    subprocess.run(["scripts/m2/start-b0.sh", ".venv/bin/python", "-m", "scripts.m2.smoke"],
                   check=True, timeout=120)
