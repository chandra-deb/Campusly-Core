"""T01/T02/T08 contract tests, without endpoint/domain assumptions."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas.writing.posts import CreatePostRequest, UpdatePostRequest, PostViewer, PublicPostSummary
from app.schemas.writing.comments import CommentResponse, CommentViewer
from app.schemas.writing.collections import CollectionMembershipRequest
from app.schemas.writing.moderation import CreateReportRequest
from app.schemas.writing.common import AuthorSummary
from app.services.writing.policy import project_public_post, project_comment_author
from tests.test_writing.fixtures import SUCCESS_FIXTURES, ERROR_FIXTURE, SHARED_PRIVACY
from app.schemas.writing.common import ActivitySummary, Page, WritingConfig, WritingError
from app.schemas.writing.posts import OwnerPostDetail
from app.schemas.writing.moderation import PostModeration


@pytest.mark.parametrize("schema,payload", [
    (CreatePostRequest, {"student_id": 1}), (CreatePostRequest, {"title": None}),
    (CreatePostRequest, {"title": "Unused title"}),
    (UpdatePostRequest, {"expected_version": 1, "title": "Unused title"}),
    (CreatePostRequest, {"is_anonymous": "true"}), (CreatePostRequest, {"activity_ids": [True]}),
    (UpdatePostRequest, {"expected_version": 1, "body": None}),
    (UpdatePostRequest, {"expected_version": 0}),
    (CollectionMembershipRequest, {"position": -1}),
    (CollectionMembershipRequest, {"position": 2**31}),
    (CollectionMembershipRequest, {"position": "2"}),
    (CreateReportRequest, {"category": "BAD"}),
])
def test_mutation_allowlists(schema, payload):
    with pytest.raises(ValidationError):
        schema.model_validate(payload)


def test_empty_draft_and_patch_omission():
    assert CreatePostRequest().body == ""
    assert UpdatePostRequest(expected_version=1).model_fields_set == {"expected_version"}
    assert CollectionMembershipRequest().position is None
    assert CollectionMembershipRequest(position=2**31 - 1).position == 2**31 - 1


def test_anonymous_projection_defends_even_against_incorrect_author_input():
    now = datetime.now(timezone.utc)
    post = SimpleNamespace(id=1, student_id=123, is_anonymous=True, body="Body",
        published_at=now, edited_at=None, like_count=0, read_count=0, comment_count=0)
    student = SimpleNamespace(id=123)
    user = SimpleNamespace(name="SECRET")
    response = project_public_post(post, AuthorSummary(student_id=123, name="SECRET"), [], PostViewer())
    assert response.author is None
    assert "title" not in response.model_dump()
    assert "SECRET" not in response.model_dump_json()
    comment = SimpleNamespace(student_id=123)
    projection = project_comment_author(post, comment, student, user)
    assert projection.model_dump() == {"author": None, "author_label": "AUTHOR", "is_post_author": True}
    assert response.model_dump(mode="json")["published_at"].endswith("Z")
    with pytest.raises(ValidationError):
        PublicPostSummary(**{**response.model_dump(), "author": {"student_id": 123, "name": "SECRET"}})


def test_tombstone_forbids_identity_and_body():
    payload = dict(id=1, post_id=1, parent_id=None, body=None, author=None,
        author_label="UNAVAILABLE", is_post_author=False, created_at=datetime.now(timezone.utc),
        unavailable=True, reply_count=2, viewer=CommentViewer())
    assert CommentResponse(**payload).reply_count == 2
    with pytest.raises(ValidationError):
        CommentResponse(**{**payload, "body": "SECRET"})


@pytest.mark.parametrize("schema,payload", SUCCESS_FIXTURES)
def test_all_response_family_fixtures(schema, payload):
    assert schema.model_validate(payload).model_dump(mode="json") == payload


def test_error_fixture():
    from app.schemas.writing.common import WritingError
    assert WritingError.model_validate(ERROR_FIXTURE).details.code == "DAILY_POST_LIMIT_REACHED"


@pytest.mark.parametrize("key,schema", [
    ("anonymous_post", PublicPostSummary), ("author_reply", CommentResponse),
    ("tombstone", CommentResponse), ("owner_draft", OwnerPostDetail),
    ("post_moderation", PostModeration), ("unavailable_activity", ActivitySummary),
    ("terminal_page", Page[PublicPostSummary]), ("disabled_config", WritingConfig),
    ("daily_limit_error", WritingError),
])
def test_exact_shared_privacy_json(key, schema):
    assert schema.model_validate(SHARED_PRIVACY[key]).model_dump(mode="json", exclude_unset=True) == SHARED_PRIVACY[key]
