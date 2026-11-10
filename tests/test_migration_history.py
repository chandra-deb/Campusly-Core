"""Verify historical revision files cannot disappear from a release."""
import subprocess

import pytest

from scripts.check_migration_history import check_history


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def migration_repo(tmp_path):
    git(tmp_path, "init", "--initial-branch=main")
    git(tmp_path, "config", "user.name", "Migration test")
    git(tmp_path, "config", "user.email", "migration@example.test")
    versions = tmp_path / "alembic/versions"
    versions.mkdir(parents=True)
    (versions / "first.py").write_text("revision = 'first'\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "initial")
    return tmp_path, git(tmp_path, "rev-parse", "HEAD")


@pytest.mark.parametrize("action", ["modify", "delete", "rename"])
def test_blocks_rewritten_migration_files(migration_repo, action):
    repo, base = migration_repo
    path = repo / "alembic/versions/first.py"
    if action == "modify":
        path.write_text("revision = 'rewritten'\n")
    elif action == "delete":
        path.unlink()
    else:
        path.rename(path.with_name("renamed.py"))
    git(repo, "add", ".")
    git(repo, "commit", "-m", action)
    with pytest.raises(ValueError, match="must not be changed or deleted"):
        check_history(base=base, cwd=repo)


def test_requires_committed_migrations_and_allows_new_committed_files(migration_repo):
    repo, base = migration_repo
    (repo / "alembic/versions/new.py").write_text("revision = 'next'\n")
    with pytest.raises(ValueError, match="Commit all migration changes"):
        check_history(require_clean=True, cwd=repo)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "new migration")
    check_history(base=base, require_clean=True, cwd=repo)


@pytest.mark.parametrize("branch", ["main", "staging", "feature/experiment"])
def test_shared_image_publication_requires_release_branch(migration_repo, branch):
    repo, _ = migration_repo
    if branch != "main":
        git(repo, "checkout", "-b", branch)
    if branch.startswith("feature/"):
        with pytest.raises(ValueError, match="Publish shared release images"):
            check_history(require_release_branch=True, cwd=repo)
    else:
        check_history(require_release_branch=True, cwd=repo)
