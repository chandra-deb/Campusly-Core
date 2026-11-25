"""Start isolated loopback services for the lifetime of a child command."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

import httpx
from sqlalchemy import create_engine

from tests.database import temporary_postgres
from tests.migrations import migrate

ROOT = Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def process(args, env):
    child = subprocess.Popen(args, env=env)
    try:
        yield child
    finally:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def wait_ready(url, child, *, attempts=300):
    with httpx.Client(trust_env=False) as client:
        for _ in range(attempts):
            if child.poll() is not None:
                raise RuntimeError("Lab service exited during startup")
            try:
                if client.get(url, timeout=0.5).is_success:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)
    raise RuntimeError("Service readiness timed out")


def run(topology, command):
    if topology not in {"b0", "b1"}:
        raise ValueError("Unknown topology")
    with ExitStack() as stack:
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        binary = Path(directory) / "gateway"
        if topology == "b1":
            subprocess.run(["go", "build", "-o", binary, "."], check=True,
                           cwd=ROOT / "services/realtime-gateway")
        project = "cams-m2-" + uuid4().hex
        compose = ["docker", "compose", "--env-file", "/dev/null", "-p", project,
                   "-f", str(ROOT / "scripts/m2/compose.override.yml")]
        # Docker may reassign an automatically published port after stop/start.
        redis_password = secrets.token_urlsafe(32)
        compose_env = dict(os.environ, CHAT_LAB_REDIS_PORT=str(free_port()),
                           CHAT_LAB_REDIS_PASSWORD=redis_password)
        stack.callback(subprocess.run, compose + ["down", "-v"], check=True, env=compose_env)
        subprocess.run(compose + ["up", "-d"], check=True, env=compose_env)
        container = subprocess.check_output(compose + ["ps", "-q", "chat-redis"], text=True, env=compose_env).strip()
        port = subprocess.check_output(compose + ["port", "chat-redis", "6379"], text=True, env=compose_env)
        redis = f"redis://:{redis_password}@127.0.0.1:" + port.strip().rsplit(":", 1)[1]
        url = stack.enter_context(temporary_postgres())
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
        try:
            with engine.connect() as db:
                migrate(db)
        finally:
            engine.dispose()
        api_port = str(free_port())
        api = "http://127.0.0.1:" + api_port
        base = dict(PATH=os.environ["PATH"], CAMS_ENV_FILE="/dev/null",
                    DATABASE_URL=url.render_as_string(hide_password=False),
                    REDIS_URL=redis, CHAT_ADMISSION_URL=api, SECRET_KEY=secrets.token_urlsafe(32),
                    CHAT_LINK_KEY=secrets.token_urlsafe(32), CHAT_SUBSCRIBE_KEY=secrets.token_urlsafe(32),
                    FRONTEND_BASE_URL="https://cams.example.test",
                    WRITING_ENABLED=os.environ.get("CHAT_LAB_WRITING_ENABLED", "false"))
        def start(args, env):
            return stack.enter_context(process(args, env))
        server = start([sys.executable, "-m", "uvicorn", "app.main:app", "--port", api_port,
                        "--lifespan", "off", "--no-access-log", "--ws", "websockets",
                        "--ws-ping-interval", "10", "--ws-ping-timeout", "30",
                        "--ws-max-size", "4096"], base)
        wait_ready(api, server)
        worker = start([sys.executable, "-m", "app.services.chat_dispatcher"], base)
        ws = api.replace("http:", "ws:")
        gateway = server
        if topology == "b1":
            addr = "127.0.0.1:" + str(free_port())
            gateway = start([binary], dict(REDIS_URL=redis, GATEWAY_ADDR=addr, CHAT_ADMISSION_URL=api,
                                           CHAT_SUBSCRIBE_KEY=base["CHAT_SUBSCRIBE_KEY"]))
            wait_ready("http://" + addr + "/healthz", gateway)
            ws = "ws://" + addr
        if command:
            env = dict(base, LAB_API=api, LAB_WS=ws, LAB_TOPOLOGY=topology,
                       LAB_REDIS_CONTAINER=container, LAB_GATEWAY_PID=str(gateway.pid),
                       LAB_API_PID=str(server.pid), LAB_WORKER_PID=str(worker.pid))
            return subprocess.run(command, env=env).returncode
        print(f"{topology} ready at {api} and {ws}", flush=True)
        while server.poll() is None and worker.poll() is None and gateway.poll() is None:
            time.sleep(1)
        return 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sys.exit(run(sys.argv[1], sys.argv[2:]))
