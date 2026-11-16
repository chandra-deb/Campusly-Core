"""Inject a Lua command failure in an isolated, disposable Redis container.

No host ports or application volumes are attached. Run from the backend root.
"""
import ast
import json
import subprocess
import time
import uuid
from pathlib import Path

module = ast.parse(Path("app/core/lua_scripts.py").read_text())
script = next(ast.literal_eval(node.value) for node in module.body
              if isinstance(node, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "ATOMIC_REGISTRATION_SCRIPT" for t in node.targets))
name = "cams-review-redis-" + uuid.uuid4().hex[:12]

def docker(*args):
    return subprocess.run(["docker", *args], check=True, text=True,
                          capture_output=True).stdout.strip()

started = False
try:
    docker("run", "--detach", "--rm", "--network", "none", "--name", name, "redis:alpine")
    started = True
    for _ in range(30):
        if docker("exec", name, "redis-cli", "PING") == "PONG":
            break
        time.sleep(0.1)
    print("Redis version:", docker("exec", name, "redis-cli", "INFO", "server").splitlines()[1])
    docker("exec", name, "redis-cli", "SET", "audit:stream", "wrong-type")
    result = docker("exec", name, "redis-cli", "--raw", "EVAL", script, "4",
                    "audit:count", "audit:participants", "audit:stream", "audit:seq",
                    "1", "2", "1", "1", "86400", "1", "0", "0", "0", "0", "0", "0")
    receipt = json.loads(docker("exec", name, "redis-cli", "--raw", "HGET", "audit:participants", "1"))
    count = docker("exec", name, "redis-cli", "--raw", "GET", "audit:count")
    assert "WRONGTYPE" in result and receipt["status"] == "REGISTERED" and count == "1"
    print("Confirmed: WRONGTYPE at XADD leaves REGISTERED receipt and count=1; no stream event exists.")
finally:
    if started:
        docker("rm", "--force", name)
