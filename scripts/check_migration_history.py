#!/usr/bin/env python3
"""Enforce append-only migration files in CI and committed release migrations."""
import argparse
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def git(*args: str, cwd: Path = ROOT) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(result.stderr.strip())
    return result.stdout.strip()


def check_history(
    *, base: str | None = None, require_clean: bool = False,
    require_release_branch: bool = False, cwd: Path = ROOT,
) -> None:
    if require_release_branch:
        branch = git("branch", "--show-current", cwd=cwd)
        if branch not in {"main", "staging"}:
            raise ValueError(
                f"Publish shared release images from main or staging, not {branch or 'detached HEAD'}. "
                "Use --build-only for feature branch images."
            )
    if require_clean:
        changes = git("status", "--porcelain", "--untracked-files=all", "--", "alembic", cwd=cwd)
        if changes:
            raise ValueError(f"Commit all migration changes before publishing an image:\n{changes}")
    if base:
        changes = git(
            "diff", "--name-status", "--no-renames", "--diff-filter=DM",
            base, "HEAD", "--", "alembic/versions", cwd=cwd,
        )
        changed_migrations = [line for line in changes.splitlines() if line.endswith(".py")]
        if changed_migrations:
            raise ValueError(
                "Existing migration files must not be changed or deleted. "
                "Restore them and add a new migration instead:\n" + "\n".join(changed_migrations)
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="Git revision to compare with HEAD (requires fetched history)")
    parser.add_argument("--require-clean", action="store_true")
    parser.add_argument("--require-release-branch", action="store_true")
    args = parser.parse_args()
    try:
        check_history(
            base=args.base, require_clean=args.require_clean,
            require_release_branch=args.require_release_branch,
        )
    except ValueError as exc:
        print(f"Migration history check failed: {exc}", file=sys.stderr)
        return 1
    print("Migration history check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
