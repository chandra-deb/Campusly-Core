"""Opt-in real Chromium/H5/backend walkthrough on disposable PostgreSQL.

WRITING_BROWSER_TEST=1 uv run pytest tests/test_writing/test_browser.py -q
Needs sibling cams-h5 node_modules and google-chrome; never uses application DB.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import threading

import pytest
from sqlalchemy import func
from sqlmodel import select
import uvicorn

from app.core.security import hash_password
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.attendance_check import AttendanceCheck
from app.models.certificate import Certificate
from app.models.enums import ActivityStatus, ActivityType
from app.models.organization import Organization
from app.models.stamp import Stamp
from app.models.user import User
from app.models.writing import Comment, Post, PostActivity, PostLike, PostRead, Report
from tests.test_writing.test_attendance_links import seed_checks
from tests.test_writing.test_concurrency import (
    committed_actors, writing_client, writing_committed_url, writing_session_factory,
)


@pytest.mark.skipif(os.environ.get('WRITING_BROWSER_TEST') != '1', reason='Opt-in Chromium/live H5 walkthrough')
async def test_real_h5_student_walkthrough(writing_client, writing_session_factory, committed_actors, tmp_path):
    from app.main import app
    h5 = Path(__file__).resolve().parents[2].parent / 'cams-h5'
    output = Path('/tmp/opencode/campus-writing-browser')
    output.mkdir(parents=True, exist_ok=True)
    password = 'Disposable-browser-only-123!'
    actors = committed_actors
    async with writing_session_factory() as seed:
        accounts = {}
        for index, label in enumerate(('author', 'peer'), 1):
            user = await seed.get(User, actors[label].user_id)
            user.email = f'2026999000{index}@nuist.edu.cn'
            user.password_hash = hash_password(password)
            user.email_verified = True
            seed.add(user)
            accounts[label] = {'email': user.email, 'password': password}
        org = Organization(name='Disposable browser campus', created_by=actors['admin'].user_id)
        seed.add(org)
        await seed.flush()
        now = datetime.now(timezone.utc)
        activity = Activity(org_id=org.id, created_by=actors['admin'].user_id,
            title='Browser reflection activity', description='Synthetic disposable acceptance activity',
            type=ActivityType.GENERAL, status=ActivityStatus.COMPLETED,
            start_date=now-timedelta(days=1), end_date=now-timedelta(hours=20), published_at=now-timedelta(days=2))
        seed.add(activity)
        await seed.flush()
        check = await seed_checks(seed, activity.id, actors['author'].student_id)
        activity_id, check_id, scanned_at = activity.id, check.id, check.scanned_at
        await seed.commit()

    api_socket = socket.socket()
    api_socket.bind(('127.0.0.1', 0))
    api_socket.listen(128)
    api_url = f'http://127.0.0.1:{api_socket.getsockname()[1]}/api'
    # Build the actual registered pages against this test server, not a mocked API.
    build = await asyncio.to_thread(subprocess.run, ['npm', 'run', 'build:h5'], cwd=h5,
        env={**os.environ, 'VITE_API_BASE_URL': api_url}, capture_output=True, text=True, timeout=120)
    assert build.returncode == 0, build.stderr

    class QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    static = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=str(h5 / 'dist/build/h5')))
    thread = threading.Thread(target=static.serve_forever, daemon=True)
    thread.start()
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', access_log=False, ws='none'))
    serving = asyncio.create_task(server.serve(sockets=[api_socket]))
    fixture = tmp_path / 'browser-input.json'
    fixture.write_text(json.dumps({'base_url': f'http://127.0.0.1:{static.server_port}',
        'activity_id': activity_id, 'accounts': accounts, 'output': str(output)}))
    process = None
    try:
        process = await asyncio.create_subprocess_exec('node', str(Path(__file__).with_name('browser_smoke.mjs')), str(fixture),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=180)
        assert process.returncode == 0, stderr.decode()
        result = json.loads(stdout)
        assert result['completed'] is True
        async with writing_session_factory() as verify:
            post = await verify.get(Post, result['post_id'])
            assert post.status == 'PUBLISHED' and post.hidden_at is None and post.deleted_at is None
            assert post.like_count == 1 and post.read_count == 1 and post.comment_count == 1
            assert await verify.get(PostActivity, (post.id, activity_id)) is not None
            assert await verify.get(PostLike, (post.id, actors['peer'].student_id)) is not None
            assert await verify.get(PostRead, (post.id, actors['peer'].user_id)) is not None
            comments = (await verify.exec(select(Comment).where(Comment.post_id == post.id))).all()
            assert len(comments) == 2 and sum(c.author_hidden_at is not None for c in comments) == 1
            report = await verify.get(Report, result['report_id'])
            assert report.status == 'OPEN' and report.post_id == post.id
            for model in (Stamp, Certificate, ActivityRegistration):
                assert (await verify.exec(select(func.count()).select_from(model))).one() == 0
            unchanged = await verify.get(AttendanceCheck, check_id)
            assert unchanged.is_valid and unchanged.scanned_at == scanned_at
    finally:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        server.should_exit = True
        await serving
        static.shutdown()
        static.server_close()
        thread.join(timeout=5)
        api_socket.close()
