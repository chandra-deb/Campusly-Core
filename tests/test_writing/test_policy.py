"""Shared normalization, cursors, gates and scoped privacy boundary."""
import base64
import json
import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import StatementError

from app.exceptions import ValidationError
from app.api.dependencies.writing import require_writing_enabled
from app.api.endpoints.writing.route import WritingRoute
from app.schemas.writing.posts import CreatePostRequest
from app.services.writing.policy import (
    normalize_writing_text, validate_post_text, encode_cursor, decode_cursor,
    comment_is_visible, normalize_collection_name, read_threshold_seconds,
    validate_text, RAW_CAPS,
)
from tests.test_writing.fixtures import SHARED_NORMALIZATION


@pytest.mark.parametrize("case", SHARED_NORMALIZATION["cases"], ids=lambda case: case["id"])
def test_exact_shared_normalization(case):
    if "error" in case:
        with pytest.raises(ValidationError) as exc:
            normalize_writing_text(case["input"], field=case["field"])
        assert exc.value.details["code"] == case["error"]
    else:
        normalized = normalize_writing_text(case["input"], field=case["field"])
        assert normalized.stored_text == case["stored_text"]
        assert normalized.counted_text == case["counted_text"]
        assert normalized.char_count == case["char_count"]


@pytest.mark.parametrize("boundary", SHARED_NORMALIZATION["boundaries"], ids=lambda case: case["field"])
def test_exact_shared_boundaries(boundary):
    field, minimum, maximum = boundary["field"], boundary["min"], boundary["max"]
    assert RAW_CAPS[field] == boundary["raw_cap"]
    for count in (minimum, maximum):
        assert validate_text("文" * count, field=field, minimum=minimum, maximum=maximum).char_count == count
    for count, code in ((minimum - 1, "TEXT_TOO_SHORT"), (maximum + 1, "TEXT_TOO_LONG")):
        with pytest.raises(ValidationError) as exc:
            validate_text("😀" * count, field=field, minimum=minimum, maximum=maximum)
        assert exc.value.details["code"] == code
    assert normalize_writing_text(" " * boundary["raw_cap"], field=field).char_count == 0
    with pytest.raises(ValidationError) as exc:
        normalize_writing_text(" " * (boundary["raw_cap"] + 1), field=field)
    assert exc.value.details["code"] == "TEXT_TOO_LONG"


@pytest.mark.parametrize("field,maximum", [("name", 80), ("description", 500), ("details", 2000), ("reason", 1000)])
def test_unspecified_field_raw_caps_do_not_add_contract_limits(field, maximum):
    # Only body/comment have per-field raw caps. Other fields
    # are bounded by normalized lengths and the scoped 256KiB request cap.
    assert field not in RAW_CAPS
    assert validate_text(" " * (maximum * 4 + 1) + "x", field=field, maximum=maximum).char_count == 1


@pytest.mark.parametrize("value", ["a\x01b", "a\ud800b"])
def test_forbidden_controls(value):
    with pytest.raises(ValidationError) as exc:
        normalize_writing_text(value, field="body")
    assert exc.value.details["code"] == "INVALID_TEXT"
    assert value not in str(exc.value)


def test_bounds_and_drafts():
    assert validate_post_text("").char_count == 0
    with pytest.raises(ValidationError):
        validate_post_text("  " * 300, published=True)
    assert validate_post_text("x" * 500, published=True).char_count == 500
    assert validate_post_text("x" * 10000, published=True).char_count == 10000
    with pytest.raises(ValidationError):
        validate_post_text("x" * 10001)
    with pytest.raises(ValidationError):
        normalize_writing_text(" " * 40001, field="body")
    assert normalize_collection_name("  STRAẞE \n X ") == ("STRAẞE X", "strasse x")


def test_cursor_roundtrip_and_privacy():
    key = {"published_at": datetime.now(timezone.utc), "post_id": 42}
    cursor = encode_cursor(key, kind="feed")
    assert decode_cursor(cursor, kind="feed") == key
    raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    assert set(raw) == {"v", "key"}
    assert set(raw["key"]) == {"published_at", "post_id"}
    assert decode_cursor(encode_cursor({"null_group": 1, "position": None, "post_id": 3}, kind="collection_posts"), kind="collection_posts")["position"] is None


@pytest.mark.parametrize("payload", [
    {"v": True, "key": {"activity_id": 1}}, {"v": 2, "key": {"activity_id": 1}},
    {"v": 1, "key": {"activity_id": True}}, {"v": 1, "key": {"activity_id": -1}},
    {"v": 1, "key": {"activity_id": 1, "student_id": 12}},
])
def test_malformed_cursor_payload(payload):
    value = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    with pytest.raises(ValidationError) as exc:
        decode_cursor(value, kind="activities")
    assert exc.value.details == {"code": "INVALID_CURSOR"}


@pytest.mark.parametrize("value", ["", "!", "a" * 2049, "e30", "null"])
def test_malformed_cursor_encoding(value):
    with pytest.raises(ValidationError):
        decode_cursor(value, kind="feed")


def test_visibility_and_threshold():
    comment = SimpleNamespace(deleted_at=None, author_hidden_at=None, admin_hidden_at=None)
    assert comment_is_visible(comment)
    comment.author_hidden_at = datetime.now(timezone.utc)
    assert not comment_is_visible(comment)
    assert [read_threshold_seconds(n) for n in (0, 500, 1000, 10000)] == [10, 15, 30, 30]


@pytest.mark.asyncio
async def test_lock_and_sql_counter_delta(db_session, student_profile):
    from sqlalchemy import update
    from app.models.writing import Post
    from app.services.writing.policy import lock_post, apply_comment_visibility_delta
    post = Post(student_id=student_profile.id)
    db_session.add(post)
    await db_session.flush()
    await db_session.exec(update(Post).where(Post.id == post.id).values(body="Refreshed body")
                          .execution_options(synchronize_session=False))
    assert post.body == ""
    locked = await lock_post(db_session, post.id)
    assert locked is post
    assert post.body == "Refreshed body"
    await apply_comment_visibility_delta(db_session, post, before=False, after=True)
    assert post.comment_count == 1
    await apply_comment_visibility_delta(db_session, post, before=False, after=False)
    assert post.comment_count == 1
    await apply_comment_visibility_delta(db_session, post, before=True, after=False)
    assert post.comment_count == 0
    await db_session.refresh(post)
    assert post.comment_count == 0
    with pytest.raises(Exception) as exc:
        await lock_post(db_session, 2147483647)
    assert exc.value.details == {"code": "RESOURCE_NOT_FOUND"}


@pytest.mark.asyncio
async def test_batch_projection_readability_masking_and_likes(db_session, student_profile, published_activity):
    from datetime import date
    from app.models.enums import ActivityStatus
    from app.models.writing import Post, PostActivity, PostLike
    from app.services.writing.policy import project_post_page
    now = datetime(2026, 11, 15, tzinfo=timezone.utc)
    named = Post(student_id=student_profile.id, body="Plain body", status="PUBLISHED",
                 published_at=now, published_date=date(2026, 11, 15))
    anonymous = Post(student_id=student_profile.id, body="Other body", status="PUBLISHED",
                     is_anonymous=True, published_at=now.replace(day=16), published_date=date(2026, 11, 16))
    db_session.add_all([named, anonymous])
    await db_session.flush()
    db_session.add(PostActivity(post_id=named.id, activity_id=published_activity.id))
    db_session.add(PostLike(post_id=named.id, student_id=student_profile.id))
    await db_session.flush()
    page = await project_post_page(db_session, [anonymous, named], viewer_student_id=student_profile.id)
    assert [p.id for p in page] == [anonymous.id, named.id]
    assert page[0].author is None and page[0].activities == []
    assert page[1].author.student_id == student_profile.id
    assert page[1].viewer.has_liked and page[1].viewer.can_edit
    assert page[1].activities[0].activity_id == published_activity.id
    published_activity.status = ActivityStatus.CANCELLED
    await db_session.flush()
    page = await project_post_page(db_session, [named], viewer_student_id=None)
    assert page[0].activities[0].model_dump() == {
        "activity_id": None, "title": "Activity unavailable", "unavailable": True}
    assert not page[0].viewer.has_liked and not page[0].viewer.can_delete
    assert await project_post_page(db_session, [], viewer_student_id=None) == []


@pytest.mark.asyncio
async def test_scoped_boundary_and_disabled_gate(monkeypatch, caplog):
    from app.core.config import settings
    monkeypatch.setattr(settings, "WRITING_ENABLED", False)
    app = FastAPI()
    router = APIRouter(route_class=WritingRoute)

    @router.post("/validation")
    async def validation(payload: CreatePostRequest):
        return payload.model_dump()

    @router.get("/db")
    async def db():
        logging.getLogger("sqlalchemy.engine.Engine").info("SQL SECRET identity")
        raise StatementError("SECRET", "INSERT SECRET", {"body": "SECRET"}, Exception("SECRET"))

    @router.get("/normal", dependencies=[Depends(require_writing_enabled)])
    async def normal():
        return {"secret": "must not return"}

    @router.get("/config")
    async def config():
        return {"enabled": False}

    app.include_router(router)
    with caplog.at_level(logging.INFO, logger="sqlalchemy.engine.Engine"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/validation", json={"title": {"SECRET": "SECRET"}})
            assert response.status_code == 422
            assert "SECRET" not in response.text and "input" not in response.text
            response = await client.get("/db")
            assert response.status_code == 500
            assert "SECRET" not in response.text
            assert response.headers["cache-control"] == "private, no-store"
            response = await client.get("/normal")
            assert response.status_code == 503 and response.json()["details"]["code"] == "WRITING_DISABLED"
            assert (await client.get("/config")).status_code == 200
            assert (await client.post("/validation", content=b"x" * (256 * 1024 + 1))).status_code == 413
        logging.getLogger("sqlalchemy.engine.Engine").info("unrelated SQL visible")
    assert "SQL SECRET" not in caplog.text
    assert "unrelated SQL visible" in caplog.text
