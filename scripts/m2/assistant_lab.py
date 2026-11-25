"""Run the real assistant stack against synthetic accounts and temporary PostgreSQL."""

import argparse
import asyncio
from contextlib import ExitStack, chdir
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import time
import subprocess
import sys
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from scripts.m2.lab import free_port, process, wait_ready
from tests.database import temporary_postgres
from app.core.config import settings
from app.models.activity_session import ActivitySession
from app.models.enums import ActivityType
from app.models.chat import ChatMember
from app.services import activity_chat
from tests.factories import (
    assign_president, create_activity, create_organization, create_registration, create_student, create_user,
    create_waitlist_entry,
)
from tests.migrations import migrate


async def seed(url, chat_link_key=None):
    engine = create_async_engine(url)
    password = secrets.token_urlsafe(20)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as db:
            org = await create_organization(db, name="Sample Workshop Society")
            second_org = await create_organization(db, name="Sample Debate Society")
            unrelated = await create_organization(db, name="Unrelated Society")
            start = (datetime.now(timezone.utc) + timedelta(days=7)).replace(hour=6, minute=0, second=0, microsecond=0)
            workshop = await create_activity(db, org=org, title="Sample Python Workshop",
                                             activity_type=ActivityType.WORKSHOP, start_date=start)
            workshop.discussion_pending = True
            await db.flush()
            with patch.object(settings, "CHAT_LINK_KEY", chat_link_key):
                room = await activity_chat.provision(db, workshop.id, commit=False)
            db.add(ActivitySession(activity_id=workshop.id, session_number=1, session_date=start.date(),
                                   start_time=start, end_time=start + timedelta(hours=2), location="Room 12"))
            await create_activity(db, org=unrelated, title="Unrelated Workshop",
                                  activity_type=ActivityType.WORKSHOP, start_date=start - timedelta(days=1))
            actors = []
            for number in range(202601101, 202601103):
                login = str(number)
                user = await create_user(db, email=f"{login}@nuist.edu.cn", password=password)
                user.email_verified = True
                student = await create_student(db, user=user, student_id=login)
                if not actors:
                    await assign_president(db, student=student, organization=org)
                    await assign_president(db, student=student, organization=second_org)
                    await create_registration(db, student=student, activity=workshop)
                    db.add(ChatMember(room_id=room.id, student_id=student.id))
                else:
                    await create_waitlist_entry(db, student=student, activity=workshop)
                actors.append(login)
            await db.commit()
            return dict(org=org.id, actors=actors, password=password)
    finally:
        await engine.dispose()


def run(ai, h5, screenshot, review=False):
    ai, h5 = Path(ai).resolve(), Path(h5).resolve()
    screenshot = Path(screenshot).resolve() if screenshot else None
    env = {"PATH": os.environ["PATH"], "CAMS_ENV_FILE": os.devnull}
    with ExitStack() as stack:
        url = stack.enter_context(temporary_postgres())
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
        try:
            with engine.connect() as db:
                migrate(db)
        finally:
            engine.dispose()
        chat_link_key = secrets.token_urlsafe(40)
        fixture = asyncio.run(seed(url, chat_link_key))
        ai_port, api_port, web_port = (str(free_port()) for _ in range(3))
        key = secrets.token_urlsafe(40)
        ai_env = dict(env, CAMPUSLY_AI_KEY=key, CAMPUSLY_AI_PORT=ai_port)
        with chdir(ai):
            go = stack.enter_context(process([ai / "assistant"], ai_env))
            wait_ready("http://127.0.0.1:" + ai_port + "/healthz", go)
            subprocess.run([ai / "fixture"], env=ai_env, check=True)
        # This API process runs only against the disposable DB. The selected
        # endpoints do not depend on Redis or lifespan/background tasks.
        api_env = dict(env, DATABASE_URL=url.render_as_string(hide_password=False),
                       REDIS_URL="redis://127.0.0.1:1/0", SECRET_KEY=secrets.token_urlsafe(32),
                       PERSONAL_ASSISTANT_KEY=key, PERSONAL_ASSISTANT_PORT=ai_port, CHAT_LINK_KEY=chat_link_key,
                       FRONTEND_BASE_URL="https://cams.example.test")
        api_origin = "http://127.0.0.1:" + api_port
        api = stack.enter_context(process(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", api_port,
             "--lifespan", "off", "--no-access-log"], api_env))
        wait_ready(api_origin, api, attempts=900)

        origin = "http://127.0.0.1:" + web_port
        vite_env = dict(env, CI="1", VITE_API_BASE_URL=origin + "/api", CAMS_LOCAL_API_TARGET=api_origin)
        with chdir(h5):
            command = ["node", "node_modules/@dcloudio/vite-plugin-uni/bin/uni.js",
                       "--host", "127.0.0.1", "--port", web_port, "--strictPort"]
            vite = stack.enter_context(process(command, vite_env))
            wait_ready(origin, vite, attempts=900)
            if review:
                print(f"Open {origin}/#/modules/auth/pages/login", flush=True)
                print(f"Synthetic president student ID: {fixture['actors'][0]}", flush=True)
                print(f"Synthetic student ID without presidency: {fixture['actors'][1]}", flush=True)
                print(f"Synthetic password for both users: {fixture['password']}", flush=True)
                print("Stop with Ctrl+C to remove the lab and its database.", flush=True)
                while api.poll() is None and vite.poll() is None and go.poll() is None:
                    time.sleep(0.5)
            else:
                subprocess.run(["node", "tests/personal-assistant-lab.mjs"], check=True,
                               input=json.dumps(dict(fixture, origin=origin, screenshot=str(screenshot))),
                               text=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ai", help="Directory containing the Go assistant and fixture binaries")
    parser.add_argument("h5", help="Matching H5 worktree")
    parser.add_argument("screenshot", nargs="?", help="Path for the automated browser screenshot")
    parser.add_argument("--review", action="store_true", help="Keep a disposable local stack open for manual review")
    args = parser.parse_args()
    if not args.review and not args.screenshot:
        parser.error("a screenshot path is required for automated verification")
    try:
        run(args.ai, args.h5, args.screenshot, review=args.review)
    except KeyboardInterrupt:
        pass
