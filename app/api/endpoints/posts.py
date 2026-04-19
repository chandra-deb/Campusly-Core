"""Endpoints for social module MVP (posts, feeds, tags, likes)."""

from datetime import datetime
import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.core import get_session
from app.api.dependencies.social_posts import (
    SocialPostPermissionVerifier,
    get_social_post_verifier,
)
from app.models.enums import PostType
from app.models.student import Student
from app.models.user import User
from app.schemas.post import (
    AddPostActivityTagRequest,
    AddPostMediaAssetsRequest,
    OrganizationPostCreateRequest,
    PostCommentCreateRequest,
    PostCommentResponse,
    PostCommentUpdateRequest,
    PostCreateRequest,
    PostDetailResponse,
    PostLikeActionResponse,
    PostListFilters,
    PostListResponse,
    PostResponse,
    PostUpdateRequest,
    RecentRegisteredActivityResponse,
    ReorderPostMediaAssetsRequest,
)
from app.services.post_service import PostService

router = APIRouter(prefix="", tags=["Social"])


@router.post(
    "/posts",
    response_model=PostResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create student blog post",
)
async def create_post(
    request: PostCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Create a student blog post in draft status."""

    if request.post_type == PostType.MOMENT and request.activity_id is not None:
        await verifier.verify_student_can_create_moment(request.activity_id)

    return await PostService.create_blog_post(session=session, user=current_user, request=request)


@router.post(
    "/organizations/{org_id}/posts",
    response_model=PostResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create organization notice/recap",
)
async def create_organization_post(
    org_id: int,
    request: OrganizationPostCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Create an official organization post for a specific org."""

    await verifier.verify_org_post_create(org_id)
    return await PostService.create_org_post(
        session=session,
        user=current_user,
        org_id=org_id,
        request=request,
    )


@router.get(
    "/posts",
    response_model=PostListResponse,
    summary="Campus feed",
)
async def list_posts(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = Query(None),
    post_type: Optional[PostType] = Query(None),
    created_after: Optional[datetime] = Query(None),
    current_user: Annotated[User, Depends(get_current_user)] = None,
    session: Annotated[AsyncSession, Depends(get_session)] = None,
) -> PostListResponse:
    """List published posts visible to the current user."""

    filters = PostListFilters(post_type=post_type, created_after=created_after)
    return await PostService.list_posts(
        session=session,
        user=current_user,
        skip=skip,
        limit=limit,
        cursor=cursor,
        filters=filters,
    )


@router.get(
    "/organizations/{org_id}/posts",
    response_model=PostListResponse,
    summary="Organization feed",
)
async def list_organization_posts(
    org_id: int,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = Query(None),
    post_type: Optional[PostType] = Query(None),
    created_after: Optional[datetime] = Query(None),
    current_user: Annotated[User, Depends(get_current_user)] = None,
    session: Annotated[AsyncSession, Depends(get_session)] = None,
) -> PostListResponse:
    """List posts for a single organization feed."""

    filters = PostListFilters(
        post_type=post_type,
        organization_id=org_id,
        created_after=created_after,
    )
    return await PostService.list_posts(
        session=session,
        user=current_user,
        skip=skip,
        limit=limit,
        cursor=cursor,
        filters=filters,
    )


@router.get(
    "/activities/{activity_id}/posts",
    response_model=PostListResponse,
    summary="Activity-tagged posts",
)
async def list_activity_posts(
    activity_id: int,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = Query(None),
    post_type: Optional[PostType] = Query(None),
    created_after: Optional[datetime] = Query(None),
    current_user: Annotated[User, Depends(get_current_user)] = None,
    session: Annotated[AsyncSession, Depends(get_session)] = None,
) -> PostListResponse:
    """List posts linked to a specific activity."""

    filters = PostListFilters(
        post_type=post_type,
        activity_id=activity_id,
        created_after=created_after,
    )
    return await PostService.list_posts(
        session=session,
        user=current_user,
        skip=skip,
        limit=limit,
        cursor=cursor,
        filters=filters,
    )


@router.get(
    "/posts/activity-tags/recent-registered-activities",
    response_model=list[RecentRegisteredActivityResponse],
    summary="Recent registered activities for tag picker",
)
async def list_recent_registered_activities_for_tagging(
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[RecentRegisteredActivityResponse]:
    """Return latest five registered activities for student tagging UX."""

    assert student.id is not None, "Student must have an ID"
    return await PostService.list_recent_registered_activities(
        session=session,
        student_id=student.id,
        limit=5,
    )


@router.get(
    "/posts/{post_id}",
    response_model=PostDetailResponse,
    summary="Get post detail",
)
async def get_post(
    post_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostDetailResponse:
    """Get post detail if user has read access."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_read_permission(post)
    return await PostService.get_post_detail(session=session, post_id=post_id, current_user_id=current_user.id)


@router.get(
    "/posts/{post_id}/comments",
    response_model=list[PostCommentResponse],
    summary="List post comments",
)
async def list_post_comments(
    post_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[PostCommentResponse]:
    """List comments for a post if user has read access."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_read_permission(post)
    return await PostService.list_post_comments(session=session, post_id=post_id)


@router.post(
    "/posts/{post_id}/comments",
    response_model=PostCommentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create post comment",
)
async def create_post_comment(
    post_id: int,
    request: PostCommentCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostCommentResponse:
    """Create a top-level comment on a published post."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_read_permission(post)
    return await PostService.create_post_comment(
        session=session,
        post_id=post_id,
        user=current_user,
        request=request,
    )


@router.patch(
    "/posts/{post_id}/comments/{comment_id}",
    response_model=PostCommentResponse,
    summary="Update post comment",
)
async def update_post_comment(
    post_id: int,
    comment_id: int,
    request: PostCommentUpdateRequest,
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostCommentResponse:
    """Update a comment owned by the current user or by admin override."""

    comment = await PostService.get_post_comment_entity(session=session, post_id=post_id, comment_id=comment_id)
    await verifier.verify_comment_edit_permission(comment)
    return await PostService.update_post_comment(
        session=session,
        post_id=post_id,
        comment_id=comment_id,
        request=request,
    )


@router.delete(
    "/posts/{post_id}/comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete post comment",
)
async def delete_post_comment(
    post_id: int,
    comment_id: int,
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Delete a comment owned by the current user or by admin override."""

    comment = await PostService.get_post_comment_entity(session=session, post_id=post_id, comment_id=comment_id)
    await verifier.verify_comment_edit_permission(comment)
    await PostService.delete_post_comment(session=session, post_id=post_id, comment_id=comment_id)


@router.patch(
    "/posts/{post_id}",
    response_model=PostResponse,
    summary="Update post",
)
async def update_post(
    post_id: int,
    request: PostUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Update post content/metadata by owner, org president, or admin."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    return await PostService.update_post(
        session=session,
        user_id=current_user.id,
        post_id=post_id,
        request=request,
    )


@router.post(
    "/posts/{post_id}/publish",
    response_model=PostResponse,
    summary="Publish post",
)
async def publish_post(
    post_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Transition a draft post into published state."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    return await PostService.publish_post(session=session, post_id=post_id, user_id=current_user.id)


@router.post(
    "/posts/{post_id}/archive",
    response_model=PostResponse,
    summary="Archive post",
)
async def archive_post(
    post_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Archive a draft or published post."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    return await PostService.archive_post(session=session, post_id=post_id, user_id=current_user.id)


@router.post(
    "/posts/{post_id}/activity-tags",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Add activity tag",
)
async def add_activity_tag(
    post_id: int,
    request: AddPostActivityTagRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Attach an activity to a post with role-aware guardrails."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    await verifier.verify_student_can_tag_activity(activity_id=request.activity_id, post=post)
    await PostService.add_activity_tag(
        session=session,
        post_id=post_id,
        activity_id=request.activity_id,
    )


@router.delete(
    "/posts/{post_id}/activity-tags/{activity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove activity tag",
)
async def remove_activity_tag(
    post_id: int,
    activity_id: int,
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    """Detach an activity tag from a post."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    await PostService.remove_activity_tag(session=session, post_id=post_id, activity_id=activity_id)


@router.post(
    "/posts/{post_id}/media-assets",
    response_model=PostResponse,
    summary="Add media assets to post",
)
async def add_post_media_assets(
    post_id: int,
    request: AddPostMediaAssetsRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Append media assets to an existing post."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    return await PostService.add_media_assets_to_post(
        session=session,
        user_id=current_user.id,
        post_id=post_id,
        media_asset_ids=request.media_asset_ids,
    )


@router.delete(
    "/posts/{post_id}/media-assets/{media_asset_id}",
    response_model=PostResponse,
    summary="Remove media asset from post",
)
async def remove_post_media_asset(
    post_id: int,
    media_asset_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Remove a linked media asset from a post."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    return await PostService.remove_media_asset_from_post(
        session=session,
        user_id=current_user.id,
        post_id=post_id,
        media_asset_id=media_asset_id,
    )


@router.patch(
    "/posts/{post_id}/media-assets/reorder",
    response_model=PostResponse,
    summary="Reorder post media assets",
)
async def reorder_post_media_assets(
    post_id: int,
    request: ReorderPostMediaAssetsRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[SocialPostPermissionVerifier, Depends(get_social_post_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostResponse:
    """Replace media order for a post using complete ordered list."""

    post = await PostService.get_post_entity(session=session, post_id=post_id)
    await verifier.verify_post_edit_permission(post)
    return await PostService.reorder_post_media_assets(
        session=session,
        user_id=current_user.id,
        post_id=post_id,
        ordered_media_asset_ids=request.ordered_media_asset_ids,
    )


@router.post(
    "/posts/{post_id}/likes",
    response_model=PostLikeActionResponse,
    summary="Like post",
)
async def like_post(
    post_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostLikeActionResponse:
    """Like a post (idempotent)."""

    return await PostService.like_post(session=session, post_id=post_id, user_id=current_user.id)


@router.delete(
    "/posts/{post_id}/likes/me",
    response_model=PostLikeActionResponse,
    summary="Unlike post",
)
async def unlike_post(
    post_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PostLikeActionResponse:
    """Remove current user's like from a post (idempotent)."""

    return await PostService.unlike_post(session=session, post_id=post_id, user_id=current_user.id)
