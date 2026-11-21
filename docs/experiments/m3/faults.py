"""Inject faults only into services owned by this invocation of the loopback lab."""
import asyncio
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from websockets.exceptions import ConnectionClosed

from scripts.m2.client import rooms, send, subscribe
from scripts.m2.lab import process, wait_ready


def gateway_command():
    pid = int(os.environ["LAB_GATEWAY_PID"])
    proc = Path(f"/proc/{pid}")
    parent = int(next(line.split()[1] for line in (proc / "status").read_text().splitlines()
                      if line.startswith("PPid:")))
    if parent != os.getppid() or urlsplit(os.environ["LAB_WS"]).hostname != "127.0.0.1":
        raise RuntimeError("Target must be a sibling launched by this loopback lab")
    command = (proc / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0")
    if os.environ["LAB_TOPOLOGY"] == "b0":
        if command[1:4] != ["-m","uvicorn","app.main:app"]:
            raise RuntimeError("Unexpected API process")
        env = {key: os.environ[key] for key in ("PATH","CAMS_ENV_FILE","DATABASE_URL","REDIS_URL",
               "SECRET_KEY","CHAT_LINK_KEY","CHAT_SUBSCRIBE_KEY","CHAT_ADMISSION_URL","FRONTEND_BASE_URL")}
        ready = os.environ["LAB_API"]
    else:
        if Path(command[0]).name != "gateway":
            raise RuntimeError("Unexpected gateway process")
        addr = urlsplit(os.environ["LAB_WS"]).netloc
        env = {key: os.environ[key] for key in ("REDIS_URL","CHAT_SUBSCRIBE_KEY","CHAT_ADMISSION_URL")}
        env["GATEWAY_ADDR"] = addr
        ready = f"http://{addr}/healthz"
    return pid, command, env, ready


def redis_command():
    target = os.environ["LAB_REDIS_CONTAINER"]
    docker = ["docker", "--config", str(Path.home()/".docker")]
    encoded = subprocess.check_output(docker + ["inspect", target], text=True)
    metadata = json.loads(encoded)[0]
    labels = metadata["Config"]["Labels"]
    port = metadata["NetworkSettings"]["Ports"]["6379/tcp"][0]
    if (not labels["com.docker.compose.project"].startswith("cams-m2-") or
            labels["com.docker.compose.service"] != "chat-redis" or
            port["HostIp"] != "127.0.0.1" or
            int(port["HostPort"]) != urlsplit(os.environ["REDIS_URL"]).port):
        raise RuntimeError("Redis target does not belong to the loopback lab")
    return docker, target


async def drain(ws, expected, timeout=4):
    seen = []
    try:
        async with asyncio.timeout(timeout):
            while not expected.issubset(seen):
                event = json.loads(await ws.recv())
                if event["event_type"] == "chat.message.created":
                    seen.append(event["entity_id"])
        # Count already queued repeats after the expected IDs have arrived.
        async with asyncio.timeout(0.15):
            while True:
                event = json.loads(await ws.recv())
                if event["event_type"] == "chat.message.created":
                    seen.append(event["entity_id"])
    except (TimeoutError, ConnectionClosed):
        pass
    return {"expected":len(expected), "received":len(set(seen) & expected),
            "duplicates":len(seen)-len(set(seen)), "unexpected":len(set(seen)-expected)}


async def run(out):
    out.mkdir(parents=True, exist_ok=False)
    def record(name, data):
        (out / (name + ".json")).write_text(json.dumps(data, indent=2))
    phase = "setup"
    try:
        docker, target = redis_command()
        pid, command, env, ready = gateway_command()
        async with AsyncExitStack() as stack:
            http = await stack.enter_async_context(httpx.AsyncClient(base_url=os.environ["LAB_API"], timeout=10))
            (path,), actors = await rooms(http, 1)
            async def listen():
                ws = await subscribe(http, path, actors[1])
                stack.push_async_callback(ws.close)
                return ws
            async def history(cursor):
                res = await http.get(path+"/messages", headers=actors[1], params={"after_sequence":cursor})
                return [m["id"] for m in res.raise_for_status().json()["messages"]]
            ws = await listen()
            phase = "duplicate"
            key = uuid4()
            first = await send(http, path, actors[0], key=key)
            retry = await send(http, path, actors[0], key=key)
            m = first.raise_for_status().json()
            record(phase, {"statuses":[first.status_code,retry.status_code],
                           "same_id":retry.raise_for_status().json()["id"] == m["id"],
                           "live":await drain(ws,{m["id"]}), "history":len(await history(0))})
            phase = "disconnect"
            await ws.close()
            missed = (await send(http,path,actors[0])).raise_for_status().json()
            started = time.perf_counter()
            ws = await listen()
            recovered = await history(m["sequence"])
            record(phase, {"recovery_ms":(time.perf_counter()-started)*1000,
                           "history_matches":recovered == [missed["id"]], "missed_live":1})
            phase = "gateway-restart"
            started = time.perf_counter()
            os.kill(pid, signal.SIGKILL)
            await asyncio.wait_for(ws.wait_closed(),5)
            down = time.perf_counter()
            replacement = stack.enter_context(process(command,env))
            await asyncio.to_thread(wait_ready,ready,replacement)
            ws = await listen()
            restored = time.perf_counter()
            probe = (await send(http,path,actors[0])).raise_for_status().json()
            record(phase, {"disconnect_ms":(down-started)*1000,"resubscribe_ms":(restored-started)*1000,
                           "history_matches":await history(missed["sequence"]) == [probe["id"]],
                           "live_after":await drain(ws,{probe["id"]})})
            phase = "redis-restart"
            started = time.perf_counter()
            await asyncio.to_thread(subprocess.run,docker+["stop","-t","1",target],check=True,stdout=subprocess.DEVNULL)
            try:
                orphan = (await send(http,path,actors[0])).raise_for_status().json()
            finally:
                await asyncio.to_thread(subprocess.run,docker+["start",target],check=True,stdout=subprocess.DEVNULL)
            await ws.close()
            async with asyncio.timeout(30):
                while True:
                    try:
                        ws = await listen()
                        break
                    except (ConnectionClosed, OSError):
                        await asyncio.sleep(0.1)
            recovered = await history(probe["sequence"])
            restored = time.perf_counter()
            check = (await send(http,path,actors[0])).raise_for_status().json()
            record(phase, {"write_while_down":True, "recovery_ms":(restored-started)*1000,
                           "history_matches":recovered == [orphan["id"]],
                           "live_after":await drain(ws,{check["id"]})})
            phase = "slow-client"
            # A deferred publish from the Redis restart can arrive on its old room
            # later. Isolate this independent fault in a newly provisioned room.
            await ws.close()
            (path,), actors = await rooms(http, 1)
            ws = await listen()
            slow = await listen()
            ids = set()
            async def healthy_reader():
                seen = []
                async with asyncio.timeout(15):
                    while len(set(seen)) < 24:
                        event = json.loads(await ws.recv())
                        if event["event_type"] == "chat.message.created":
                            seen.append(event["entity_id"])
                return seen
            healthy = asyncio.create_task(healthy_reader())
            started = time.perf_counter()
            try:
                for i in range(24):
                    result = (await send(http,path,actors[i%2],body="x"*1024)).raise_for_status()
                    ids.add(result.json()["id"])
                await asyncio.sleep(1)
                stalled_ms = (time.perf_counter()-started)*1000
                received = await healthy
                record(phase, {"stalled_read_ms":stalled_ms, "healthy_unique":len(set(received)&ids),
                               "healthy_duplicates":len(received)-len(set(received)),
                               "slow_after_read_resumed":await drain(slow,ids)})
            finally:
                healthy.cancel()
                await asyncio.gather(healthy,return_exceptions=True)
    except Exception as exc:
        record("failure",{"phase":phase,"exception":type(exc).__name__})
        raise


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1])))
