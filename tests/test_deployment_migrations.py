"""Exercise the server release ordering without Docker, SSH or a real server."""
import json
import os
from pathlib import Path
import subprocess

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/deploy-server.sh"


@pytest.fixture
def release(tmp_path):
    commands = tmp_path / "bin"
    commands.mkdir()
    docker = commands / "docker"
    docker.write_text('''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if "run" in args or "exec" in args:
    sys.stdin.read()
with open(os.environ["RELEASE_LOG"], "a") as log:
    log.write(json.dumps({"args": args, "image": os.environ.get("STAGING_BACKEND_IMAGE", os.environ.get("BACKEND_IMAGE"))}) + "\\n")
if "ps" in args:
    print("old-container")
elif args[:1] == ["inspect"]:
    print("sha256:old-image")
elif "app.migrations" in args:
    action = args[-1]
    if action == os.environ.get("FAIL_ACTION"):
        sys.exit(1)
    if action == "verify" and "previous-" in os.environ.get("STAGING_BACKEND_IMAGE", "") and os.environ.get("FAIL_OLD_VERIFY"):
        sys.exit(1)
elif "exec" in args and "sh" in args:
    if os.environ.get("FAIL_BACKUP"):
        sys.exit(1)
    sys.stdout.write("PGDMPfake-archive")
''')
    curl = commands / "curl"
    curl.write_text('#!/bin/sh\n[ -z "$FAIL_HEALTH" ]\n')
    sleep = commands / "sleep"
    sleep.write_text('#!/bin/sh\nexit 0\n')
    for path in (docker, curl, sleep):
        path.chmod(0o755)

    def run(environment="staging", via_stdin=True, **overrides):
        log = tmp_path / "commands.jsonl"
        env = {**os.environ, "PATH": f"{commands}:{os.environ['PATH']}", "RELEASE_LOG": str(log), **overrides}
        env.pop("STAGING_BACKEND_IMAGE", None)
        env.pop("BACKEND_IMAGE", None)
        command = ["bash", "-s", "--"] if via_stdin else ["bash", str(SCRIPT)]
        result = subprocess.run(
            command + [environment, "registry.example/cams:sha-abcdef0"],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=10,
            input=SCRIPT.read_text() if via_stdin else None,
        )
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        return result, calls
    return run


def actions(calls):
    result = []
    for call in calls:
        args = call["args"]
        if "app.migrations" in args:
            result.append(args[-1])
        elif "exec" in args and "sh" in args:
            result.append("backup")
        elif "pg_restore" in args:
            result.append("archive-check")
        elif "up" in args:
            result.append("replace")
    return result


def test_database_checked_and_backed_up_before_service_replacement(release):
    result, calls = release()
    assert result.returncode == 0, result.stderr
    assert actions(calls) == ["check", "backup", "archive-check", "upgrade", "verify", "replace"]
    assert all(call["image"] == "registry.example/cams:sha-abcdef0" for call in calls)


def test_production_uses_explicit_compose_files_and_the_same_checks(release):
    result, calls = release(environment="production", via_stdin=False)
    assert result.returncode == 0, result.stderr
    assert actions(calls) == ["check", "backup", "archive-check", "upgrade", "verify", "replace"]
    migration_calls = [call for call in calls if "app.migrations" in call["args"]]
    assert all("docker-compose.prod.yml" in call["args"] for call in migration_calls)
    assert all("docker-compose.override.yml" not in call["args"] for call in migration_calls)
    assert all(call["image"] == "registry.example/cams:sha-abcdef0" for call in migration_calls)


@pytest.mark.parametrize("failure,expected", [
    ({"FAIL_ACTION": "check"}, ["check"]),
    ({"FAIL_BACKUP": "1"}, ["check", "backup"]),
    ({"FAIL_ACTION": "upgrade"}, ["check", "backup", "archive-check", "upgrade"]),
])
def test_failed_preflight_backup_or_migration_never_replaces_services(release, failure, expected):
    result, calls = release(**failure)
    assert result.returncode != 0
    assert actions(calls) == expected


@pytest.mark.parametrize("incompatible", [False, True])
def test_image_rollback_requires_old_image_to_verify_schema(release, incompatible):
    env = {"FAIL_HEALTH": "1"}
    if incompatible:
        env["FAIL_OLD_VERIFY"] = "1"
    result, calls = release(**env)
    assert result.returncode != 0
    assert actions(calls).count("replace") == (1 if incompatible else 2)
    old_verify = [call for call in calls if call["args"][-1] == "verify"][-1]
    assert old_verify["image"] == "registry.example/cams:previous-staging"
