"""Service layer for social posts MVP."""

import base64
from datetime import datetime, timedelta, timezone
import json
import re
import uuid
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import selectinload
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.enums import MediaStatus, PostStatus, PostType, UserType
from app.models.enums import RegistrationStatus
from app.models.media_asset import MediaAsset
from app.models.organization import Organization
from app.models.post import Post
from app.models.post_activity_tag import PostActivityTag
from app.models.post_comment import PostComment
from app.models.post_like import PostLike
from app.models.post_media_asset import PostMediaAsset
from app.models.user import User
from app.schemas.post import (
    OrganizationPostCreateRequest,
    PostCommentCreateRequest,
    PostCommentResponse,
    PostCommentUpdateRequest,
    PostCreateRequest,
    PostDetailResponse,
    PostLinkedActivityInfo,
    PostLikeActionResponse,
    PostListFilters,
    PostListResponse,
    RecentRegisteredActivityResponse,
    PostOrganizationInfo,
    PostMediaAssetInfo,
    PostAuthorInfo,
    PostResponse,
    PostUpdateRequest,
)


class PostService:
    """Business logic for social post operations."""

    SUMMARY_MAX_LENGTH = 220
    MOMENT_POST_LIMIT_PER_ACTIVITY_24H = 5
    MOMENT_COOLDOWN_SECONDS = 60
    CURSOR_VERSION = 1

    @staticmethod
    def _generate_summary(content: str) -> str:
        """Generate a deterministic plain-text preview from Markdown/plain content."""
        text = re.sub(r"```.*?```", " ", content, flags=re.DOTALL)
        text = re.sub(r"`([^`]*)`", r"\1", text)
        text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"(^|\s)[#>*_~\-]+", " ", text)
        text = re.sub(r"\s+", " ", text).strip()

        if not text:
            text = content.strip()

        if len(text) <= PostService.SUMMARY_MAX_LENGTH:
            return text

        clipped = text[: PostService.SUMMARY_MAX_LENGTH + 1]
        if " " in clipped:
            clipped = clipped.rsplit(" ", 1)[0]
        clipped = clipped.rstrip(".,;:!? ")
        return f"{clipped}..."

    @staticmethod
    def _encode_cursor(published_at: datetime, post_id: int) -> str:
        payload = {
            "v": PostService.CURSOR_VERSION,
            "published_at": published_at.isoformat(),
            "id": post_id,
        }
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii")

    @staticmethod
    def _decode_cursor(cursor: str) -> tuple[datetime, int]:
        try:
            raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
            payload = json.loads(raw.decode("utf-8"))
            if payload.get("v") != PostService.CURSOR_VERSION:
                raise ValueError
            published_at = datetime.fromisoformat(payload["published_at"])
            post_id = int(payload["id"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise ValidationError("Invalid post feed cursor")

        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=timezone.utc)

        return published_at, post_id

    @staticmethod
    async def _get_post_with_relations(session: AsyncSession, post_id: int) -> Post:
        stmt = (
            select(Post)
            .options(
                selectinload(Post.author).selectinload(User.student),
                selectinload(Post.organization),
                selectinload(Post.activity_tags)
                .selectinload(PostActivityTag.activity)
                .selectinload(Activity.organization),
                selectinload(Post.media_links).selectinload(PostMediaAsset.media_asset),
            )
            .where(Post.id == post_id)
        )
        result = await session.exec(stmt)
        post = result.first()
        if not post:
            raise NotFoundError(f"Post with id {post_id} not found")
        return post

    @staticmethod
    async def _get_post_comment_entity(session: AsyncSession, post_id: int, comment_id: int) -> PostComment:
        stmt = (
            select(PostComment)
            .options(selectinload(PostComment.author))
            .where(
                PostComment.id == comment_id,
                PostComment.post_id == post_id,
            )
        )
        result = await session.exec(stmt)
        comment = result.first()
        if not comment:
            raise NotFoundError("Comment not found for this post")
        return comment

    @staticmethod
    def _to_post_author_info(user: Optional[User], fallback_user_id: str) -> PostAuthorInfo:
        if not user:
            return PostAuthorInfo(user_id=fallback_user_id, name="Unknown", avatar_url=None)
        return PostAuthorInfo(user_id=user.id, name=user.name, avatar_url=user.avatar_url)

    @staticmethod
    async def get_post_entity(session: AsyncSession, post_id: int) -> Post:
        """Fetch a post ORM entity with relationships for permission checks."""
        return await PostService._get_post_with_relations(session, post_id)

    @staticmethod
    async def get_post_comment_entity(session: AsyncSession, post_id: int, comment_id: int) -> PostComment:
        """Fetch a comment ORM entity for permission checks."""
        return await PostService._get_post_comment_entity(session, post_id, comment_id)

    @staticmethod
    def _validate_content_length(post_type: PostType, content: Optional[str]) -> None:
        if content is None:
            return
        if post_type == PostType.BLOG and len(content) > 10000:
            raise ValidationError("Blog content must be at most 10000 characters")
        if post_type in (PostType.NOTICE, PostType.RECAP) and len(content) > 5000:
            raise ValidationError("Notice/recap content must be at most 5000 characters")
        if post_type == PostType.MOMENT and len(content) > 1000:
            raise ValidationError("Moment content must be at most 1000 characters")

    @staticmethod
    def _validate_title_for_post_type(post_type: PostType, title: Optional[str]) -> None:
        if post_type in (PostType.BLOG, PostType.NOTICE, PostType.RECAP):
            if title is None or not title.strip():
                raise ValidationError("Title is required for BLOG, NOTICE, and RECAP posts")

    @staticmethod
    def _to_post_media_assets(post: Post) -> list[PostMediaAssetInfo]:
        ordered_links = sorted(post.media_links, key=lambda link: (link.order_index, link.id or 0))
        media_assets: list[PostMediaAssetInfo] = []
        for link in ordered_links:
            if link.media_asset is None:
                continue
            media_assets.append(
                PostMediaAssetInfo(
                    asset_id=str(link.media_asset.id),
                    public_url=link.media_asset.public_url,
                    content_type=link.media_asset.content_type,
                    file_size_bytes=link.media_asset.file_size_bytes,
                    order_index=link.order_index,
                )
            )
        return media_assets

    @staticmethod
    async def _validate_moment_guardrails(
        session: AsyncSession,
        user_id: str,
        activity_id: int,
    ) -> None:
        now = datetime.now(timezone.utc)
        last_24h = now - timedelta(hours=24)

        count_stmt = (
            select(func.count(Post.id))
            .join(PostActivityTag, PostActivityTag.post_id == Post.id)
            .where(
                Post.author_user_id == user_id,
                Post.post_type == PostType.MOMENT,
                PostActivityTag.activity_id == activity_id,
                Post.created_at >= last_24h,
            )
        )
        count_result = await session.exec(count_stmt)
        created_count = int(count_result.first() or 0)
        if created_count >= PostService.MOMENT_POST_LIMIT_PER_ACTIVITY_24H:
            raise ValidationError("Moment post limit reached for this activity in the last 24 hours")

        latest_stmt = (
            select(Post.created_at)
            .join(PostActivityTag, PostActivityTag.post_id == Post.id)
            .where(
                Post.author_user_id == user_id,
                Post.post_type == PostType.MOMENT,
                PostActivityTag.activity_id == activity_id,
            )
            .order_by(col(Post.created_at).desc())
            .limit(1)
        )
        latest_result = await session.exec(latest_stmt)
        latest_created_at = latest_result.first()
        if latest_created_at is not None:
            cooldown_threshold = latest_created_at + timedelta(seconds=PostService.MOMENT_COOLDOWN_SECONDS)
            if cooldown_threshold > now:
                raise ValidationError("Please wait before posting another moment for this activity")

    @staticmethod
    async def _validate_and_fetch_media_assets(
        session: AsyncSession,
        user_id: str,
        media_asset_ids: list[uuid.UUID],
    ) -> list[MediaAsset]:
        if not media_asset_ids:
            return []

        if len(media_asset_ids) > 10:
            raise ValidationError("A post can include at most 10 media assets")
        if len(set(media_asset_ids)) != len(media_asset_ids):
            raise ValidationError("Duplicate media_asset_ids are not allowed")

        stmt = select(MediaAsset).where(MediaAsset.id.in_(media_asset_ids))
        result = await session.exec(stmt)
        assets = list(result.all())
        assets_by_id = {asset.id: asset for asset in assets}

        if any(asset_id not in assets_by_id for asset_id in media_asset_ids):
            raise NotFoundError("One or more media assets were not found")

        ordered_assets = [assets_by_id[asset_id] for asset_id in media_asset_ids]
        for asset in ordered_assets:
            if asset.status != MediaStatus.READY:
                raise ValidationError("Only READY media assets can be linked to a post")
            if asset.uploaded_by_user_id != user_id:
                raise AuthorizationError("You can only link media assets you uploaded")

        return ordered_assets

    @staticmethod
    async def _link_media_assets_to_post(
        session: AsyncSession,
        post_id: int,
        assets: list[MediaAsset],
    ) -> None:
        for index, asset in enumerate(assets):
            session.add(
                PostMediaAsset(
                    post_id=post_id,
                    media_asset_id=asset.id,
                    order_index=index,
                )
            )

    @staticmethod
    async def _get_like_counts(session: AsyncSession, post_ids: list[int]) -> dict[int, int]:
        if not post_ids:
            return {}

        stmt = (
            select(PostLike.post_id, func.count(PostLike.id))
            .where(PostLike.post_id.in_(post_ids))
            .group_by(PostLike.post_id)
        )
        result = await session.exec(stmt)
        return {post_id: int(count) for post_id, count in result.all()}

    @staticmethod
    async def _get_comment_counts(session: AsyncSession, post_ids: list[int]) -> dict[int, int]:
        if not post_ids:
            return {}

        stmt = (
            select(PostComment.post_id, func.count(PostComment.id))
            .where(PostComment.post_id.in_(post_ids))
            .group_by(PostComment.post_id)
        )
        result = await session.exec(stmt)
        return {post_id: int(count) for post_id, count in result.all()}

    @staticmethod
    async def _get_liked_post_ids(session: AsyncSession, post_ids: list[int], user_id: str) -> set[int]:
        if not post_ids:
            return set()

        stmt = select(PostLike.post_id).where(
            PostLike.user_id == user_id,
            PostLike.post_id.in_(post_ids),
        )
        result = await session.exec(stmt)
        return set(result.all())

    @staticmethod
    async def _list_post_comments(session: AsyncSession, post_id: int) -> list[PostComment]:
        stmt = (
            select(PostComment)
            .options(selectinload(PostComment.author))
            .where(PostComment.post_id == post_id)
            .order_by(col(PostComment.created_at).desc(), col(PostComment.id).desc())
        )
        result = await session.exec(stmt)
        return list(result.all())

    @staticmethod
    def _to_post_comment_response(comment: PostComment) -> PostCommentResponse:
        return PostCommentResponse(
            id=comment.id if comment.id is not None else 0,
            post_id=comment.post_id,
            content=comment.content,
            author=PostService._to_post_author_info(comment.author, comment.author_user_id),
            created_at=comment.created_at,
            updated_at=comment.updated_at,
        )

    @staticmethod
    def _to_post_response(post: Post, like_count: int, liked_by_me: bool, comment_count: int) -> PostResponse:
        linked_activities_map: dict[int, PostLinkedActivityInfo] = {}
        for tag in post.activity_tags:
            activity = tag.activity
            if not activity or activity.id is None:
                continue

            activity_org = None
            if activity.organization and activity.organization.id is not None:
                activity_org = PostOrganizationInfo(
                    id=activity.organization.id,
                    name=activity.organization.name,
                    logo_url=activity.organization.logo_url,
                )

            linked_activities_map[activity.id] = PostLinkedActivityInfo(
                id=activity.id,
                title=activity.title,
                start_date=activity.start_date,
                end_date=activity.end_date,
                organization=activity_org,
            )

        linked_activities = sorted(linked_activities_map.values(), key=lambda activity: activity.id)

        author = PostService._to_post_author_info(post.author, post.author_user_id)

        org = None
        if post.organization:
            assert post.organization.id is not None, "Organization ID should exist for persisted organization"
            org = PostOrganizationInfo(
                id=post.organization.id,
                name=post.organization.name,
                logo_url=post.organization.logo_url,
            )

        media_assets = PostService._to_post_media_assets(post)
        images = [asset.public_url for asset in media_assets]

        return PostResponse(
            id=post.id if post.id is not None else 0,
            post_type=post.post_type,
            title=post.title,
            summary=post.summary,
            content=post.content,
            cover_image_url=post.cover_image_url,
            images=images,
            media_assets=media_assets,
            status=post.status,
            organization=org,
            author=author,
            linked_activities=linked_activities,
            like_count=like_count,
            comment_count=comment_count,
            liked_by_me=liked_by_me,
            published_at=post.published_at,
            created_at=post.created_at,
            updated_at=post.updated_at,
        )

    @staticmethod
    def _to_post_detail_response(
        post: Post,
        like_count: int,
        liked_by_me: bool,
        comment_count: int,
        comments: list[PostComment],
    ) -> PostDetailResponse:
        base = PostService._to_post_response(
            post=post,
            like_count=like_count,
            liked_by_me=liked_by_me,
            comment_count=comment_count,
        )
        return PostDetailResponse(
            **base.model_dump(),
            comments=[PostService._to_post_comment_response(comment) for comment in comments],
        )

    @staticmethod
    async def create_blog_post(
        session: AsyncSession,
        user: User,
        request: PostCreateRequest,
    ) -> PostResponse:
        if request.post_type == PostType.MOMENT and user.user_type != UserType.STUDENT:
            raise AuthorizationError("Only students can create MOMENT posts")

        PostService._validate_title_for_post_type(request.post_type, request.title)
        PostService._validate_content_length(request.post_type, request.content)
        generated_summary = PostService._generate_summary(request.content or "")
        assets = await PostService._validate_and_fetch_media_assets(
            session=session,
            user_id=user.id,
            media_asset_ids=request.media_asset_ids,
        )

        if request.post_type == PostType.MOMENT:
            if request.activity_id is None:
                raise ValidationError("activity_id is required for MOMENT posts")
            await PostService._validate_moment_guardrails(
                session=session,
                user_id=user.id,
                activity_id=request.activity_id,
            )

        post = Post(
            author_user_id=user.id,
            updated_by_user_id=user.id,
            post_type=request.post_type,
            title=request.title,
            summary=generated_summary,
            content=request.content or "",
            cover_image_url=str(request.cover_image_url) if request.cover_image_url else None,
            status=PostStatus.PUBLISHED if request.post_type == PostType.MOMENT else PostStatus.DRAFT,
            published_at=datetime.now(timezone.utc) if request.post_type == PostType.MOMENT else None,
        )
        session.add(post)
        await session.flush()

        assert post.id is not None, "Post must have an ID after flush"
        if request.post_type == PostType.MOMENT:
            assert request.activity_id is not None, "MOMENT activity_id must be present"
            session.add(PostActivityTag(post_id=post.id, activity_id=request.activity_id))

        await PostService._link_media_assets_to_post(session=session, post_id=post.id, assets=assets)
        await session.commit()
        await session.refresh(post)

        post = await PostService._get_post_with_relations(session, post.id if post.id else 0)
        return PostService._to_post_response(post, like_count=0, liked_by_me=False, comment_count=0)

    @staticmethod
    async def create_org_post(
        session: AsyncSession,
        user: User,
        org_id: int,
        request: OrganizationPostCreateRequest,
    ) -> PostResponse:
        org = await session.get(Organization, org_id)
        if not org:
            raise NotFoundError("Organization not found")

        PostService._validate_title_for_post_type(request.post_type, request.title)
        PostService._validate_content_length(request.post_type, request.content)
        generated_summary = PostService._generate_summary(request.content)

        post = Post(
            author_user_id=user.id,
            updated_by_user_id=user.id,
            organization_id=org_id,
            post_type=request.post_type,
            title=request.title,
            summary=generated_summary,
            content=request.content,
            cover_image_url=str(request.cover_image_url) if request.cover_image_url else None,
        )
        session.add(post)
        await session.commit()
        await session.refresh(post)

        post = await PostService._get_post_with_relations(session, post.id if post.id else 0)
        return PostService._to_post_response(post, like_count=0, liked_by_me=False, comment_count=0)

    @staticmethod
    async def list_recent_registered_activities(
        session: AsyncSession,
        student_id: int,
        limit: int = 5,
    ) -> list[RecentRegisteredActivityResponse]:
        """Return latest REGISTERED activities for student tag picker."""

        stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.activity).selectinload(Activity.organization),
            )
            .where(
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
            .order_by(col(ActivityRegistration.registered_at).desc())
            .limit(limit)
        )
        result = await session.exec(stmt)
        registrations = result.all()

        items: list[RecentRegisteredActivityResponse] = []
        for reg in registrations:
            activity = reg.activity
            if activity is None or activity.id is None:
                continue

            org = None
            if activity.organization is not None and activity.organization.id is not None:
                org = PostOrganizationInfo(
                    id=activity.organization.id,
                    name=activity.organization.name,
                    logo_url=activity.organization.logo_url,
                )

            items.append(
                RecentRegisteredActivityResponse(
                    id=activity.id,
                    title=activity.title,
                    start_date=activity.start_date,
                    end_date=activity.end_date,
                    registered_at=reg.registered_at,
                    organization=org,
                )
            )

        return items

    @staticmethod
    async def get_post_detail(
        session: AsyncSession,
        post_id: int,
        current_user_id: str,
    ) -> PostDetailResponse:
        post = await PostService._get_post_with_relations(session, post_id)
        comments = await PostService._list_post_comments(session, post_id)

        like_count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        like_count_result = await session.exec(like_count_stmt)
        like_count = int(like_count_result.first() or 0)

        liked_stmt = select(PostLike.id).where(
            PostLike.post_id == post_id,
            PostLike.user_id == current_user_id,
        )
        liked_result = await session.exec(liked_stmt)
        liked_by_me = liked_result.first() is not None

        return PostService._to_post_detail_response(
            post=post,
            like_count=like_count,
            liked_by_me=liked_by_me,
            comment_count=len(comments),
            comments=comments,
        )

    @staticmethod
    async def list_posts(
        session: AsyncSession,
        user: User,
        skip: int,
        limit: int,
        cursor: Optional[str],
        filters: PostListFilters,
    ) -> PostListResponse:
        clauses = [Post.status == PostStatus.PUBLISHED]

        if filters.post_type:
            clauses.append(Post.post_type == filters.post_type)
        elif not filters.include_moments:
            clauses.append(Post.post_type != PostType.MOMENT)

        if filters.created_after:
            clauses.append(Post.created_at >= filters.created_after)
        if filters.organization_id:
            clauses.append(Post.organization_id == filters.organization_id)

        if filters.activity_id:
            clauses.append(
                Post.id.in_(
                    select(PostActivityTag.post_id).where(
                        PostActivityTag.activity_id == filters.activity_id
                    )
                )
            )

        total = None

        if cursor:
            cursor_published_at, cursor_id = PostService._decode_cursor(cursor)
            clauses.append(
                or_(
                    Post.published_at < cursor_published_at,
                    and_(
                        Post.published_at == cursor_published_at,
                        Post.id < cursor_id,
                    ),
                )
            )

        where_clause = and_(*clauses)

        if not cursor:
            total_stmt = select(func.count(Post.id)).where(where_clause)
            total_result = await session.exec(total_stmt)
            total = int(total_result.one() or 0)

        stmt = (
            select(Post)
            .options(
                selectinload(Post.author),
                selectinload(Post.organization),
                selectinload(Post.activity_tags)
                .selectinload(PostActivityTag.activity)
                .selectinload(Activity.organization),
                selectinload(Post.media_links).selectinload(PostMediaAsset.media_asset),
            )
            .where(where_clause)
            .order_by(col(Post.published_at).desc(), col(Post.id).desc())
        )

        if cursor:
            stmt = stmt.limit(limit + 1)
        else:
            stmt = stmt.offset(skip).limit(limit + 1)

        result = await session.exec(stmt)
        posts = list(result.all())
        has_next = len(posts) > limit
        if has_next:
            posts = posts[:limit]

        post_ids = [p.id for p in posts if p.id is not None]
        like_count_map = await PostService._get_like_counts(session, post_ids)
        comment_count_map = await PostService._get_comment_counts(session, post_ids)
        liked_post_ids = await PostService._get_liked_post_ids(session, post_ids, user.id)

        items = [
            PostService._to_post_response(
                post,
                like_count=like_count_map.get(post.id or 0, 0),
                comment_count=comment_count_map.get(post.id or 0, 0),
                liked_by_me=(post.id or 0) in liked_post_ids,
            )
            for post in posts
        ]

        next_cursor = None
        if has_next and posts:
            last_post = posts[-1]
            if last_post.published_at is not None and last_post.id is not None:
                next_cursor = PostService._encode_cursor(last_post.published_at, last_post.id)

        return PostListResponse(
            items=items,
            total=total,
            skip=skip,
            limit=limit,
            next_cursor=next_cursor,
            has_next=has_next,
        )

    @staticmethod
    async def update_post(
        session: AsyncSession,
        user_id: str,
        post_id: int,
        request: PostUpdateRequest,
    ) -> PostResponse:
        post = await PostService._get_post_with_relations(session, post_id)

        updates = request.model_dump(exclude_unset=True)
        if not updates:
            raise ValidationError("At least one field is required for update")

        if "title" in updates:
            post.title = updates["title"]
        if "content" in updates and updates["content"] is not None:
            PostService._validate_content_length(post.post_type, updates["content"])
            post.content = updates["content"]
            post.summary = PostService._generate_summary(updates["content"])
        if "cover_image_url" in updates:
            post.cover_image_url = str(updates["cover_image_url"]) if updates["cover_image_url"] else None

        post.updated_by_user_id = user_id
        post.updated_at = datetime.now(timezone.utc)

        session.add(post)
        await session.commit()

        updated = await PostService._get_post_with_relations(session, post_id)
        like_count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        like_count_result = await session.exec(like_count_stmt)
        like_count = int(like_count_result.first() or 0)
        liked_ids = await PostService._get_liked_post_ids(session, [post_id], user_id)

        comment_count_stmt = select(func.count(PostComment.id)).where(PostComment.post_id == post_id)
        comment_count_result = await session.exec(comment_count_stmt)
        comment_count = int(comment_count_result.first() or 0)

        return PostService._to_post_response(updated, like_count, post_id in liked_ids, comment_count)

    @staticmethod
    async def publish_post(session: AsyncSession, post_id: int, user_id: str) -> PostResponse:
        post = await PostService._get_post_with_relations(session, post_id)
        if post.status != PostStatus.DRAFT:
            raise ValidationError("Only draft posts can be published")

        now = datetime.now(timezone.utc)
        post.status = PostStatus.PUBLISHED
        post.published_at = now
        post.updated_at = now
        post.updated_by_user_id = user_id

        session.add(post)
        await session.commit()

        published = await PostService._get_post_with_relations(session, post_id)
        liked_ids = await PostService._get_liked_post_ids(session, [post_id], user_id)
        comment_count_stmt = select(func.count(PostComment.id)).where(PostComment.post_id == post_id)
        comment_count_result = await session.exec(comment_count_stmt)
        comment_count = int(comment_count_result.first() or 0)
        return PostService._to_post_response(
            published,
            like_count=0,
            liked_by_me=post_id in liked_ids,
            comment_count=comment_count,
        )

    @staticmethod
    async def archive_post(session: AsyncSession, post_id: int, user_id: str) -> PostResponse:
        post = await PostService._get_post_with_relations(session, post_id)
        if post.status not in (PostStatus.DRAFT, PostStatus.PUBLISHED):
            raise ValidationError("Only draft or published posts can be archived")

        post.status = PostStatus.ARCHIVED
        post.updated_by_user_id = user_id
        post.updated_at = datetime.now(timezone.utc)

        session.add(post)
        await session.commit()

        archived = await PostService._get_post_with_relations(session, post_id)
        like_count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        like_count_result = await session.exec(like_count_stmt)
        like_count = int(like_count_result.first() or 0)
        liked_ids = await PostService._get_liked_post_ids(session, [post_id], user_id)
        comment_count_stmt = select(func.count(PostComment.id)).where(PostComment.post_id == post_id)
        comment_count_result = await session.exec(comment_count_stmt)
        comment_count = int(comment_count_result.first() or 0)
        return PostService._to_post_response(
            archived,
            like_count=like_count,
            liked_by_me=post_id in liked_ids,
            comment_count=comment_count,
        )

    @staticmethod
    async def add_activity_tag(session: AsyncSession, post_id: int, activity_id: int) -> None:
        post = await session.get(Post, post_id)
        if not post:
            raise NotFoundError(f"Post with id {post_id} not found")

        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        exists_stmt = select(PostActivityTag).where(
            PostActivityTag.post_id == post_id,
            PostActivityTag.activity_id == activity_id,
        )
        exists_result = await session.exec(exists_stmt)
        if exists_result.first() is not None:
            raise ConflictError("This activity is already tagged on the post")

        tag = PostActivityTag(post_id=post_id, activity_id=activity_id)
        session.add(tag)
        await session.commit()

    @staticmethod
    async def remove_activity_tag(session: AsyncSession, post_id: int, activity_id: int) -> None:
        stmt = select(PostActivityTag).where(
            PostActivityTag.post_id == post_id,
            PostActivityTag.activity_id == activity_id,
        )
        result = await session.exec(stmt)
        tag = result.first()
        if not tag:
            raise NotFoundError("Activity tag not found for this post")

        await session.delete(tag)
        await session.commit()

    @staticmethod
    async def add_media_assets_to_post(
        session: AsyncSession,
        user_id: str,
        post_id: int,
        media_asset_ids: list[uuid.UUID],
    ) -> PostResponse:
        post = await PostService._get_post_with_relations(session, post_id)
        assets = await PostService._validate_and_fetch_media_assets(
            session=session,
            user_id=user_id,
            media_asset_ids=media_asset_ids,
        )

        existing_ids = {link.media_asset_id for link in post.media_links}
        duplicate_ids = [asset.id for asset in assets if asset.id in existing_ids]
        if duplicate_ids:
            raise ConflictError("One or more media assets are already linked to this post")

        next_index = 0
        if post.media_links:
            next_index = max(link.order_index for link in post.media_links) + 1

        for offset, asset in enumerate(assets):
            session.add(
                PostMediaAsset(
                    post_id=post_id,
                    media_asset_id=asset.id,
                    order_index=next_index + offset,
                )
            )

        await session.commit()
        session.expire_all()

        updated = await PostService._get_post_with_relations(session, post_id)
        like_count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        like_count_result = await session.exec(like_count_stmt)
        like_count = int(like_count_result.first() or 0)
        liked_ids = await PostService._get_liked_post_ids(session, [post_id], user_id)
        comment_count_stmt = select(func.count(PostComment.id)).where(PostComment.post_id == post_id)
        comment_count_result = await session.exec(comment_count_stmt)
        comment_count = int(comment_count_result.first() or 0)
        return PostService._to_post_response(
            updated,
            like_count=like_count,
            liked_by_me=post_id in liked_ids,
            comment_count=comment_count,
        )

    @staticmethod
    async def remove_media_asset_from_post(
        session: AsyncSession,
        user_id: str,
        post_id: int,
        media_asset_id: uuid.UUID,
    ) -> PostResponse:
        stmt = select(PostMediaAsset).where(
            PostMediaAsset.post_id == post_id,
            PostMediaAsset.media_asset_id == media_asset_id,
        )
        result = await session.exec(stmt)
        link = result.first()
        if not link:
            raise NotFoundError("Media asset link not found for this post")

        await session.delete(link)
        await session.flush()

        remaining_stmt = (
            select(PostMediaAsset)
            .where(PostMediaAsset.post_id == post_id)
            .order_by(col(PostMediaAsset.order_index).asc(), col(PostMediaAsset.id).asc())
        )
        remaining_result = await session.exec(remaining_stmt)
        remaining = list(remaining_result.all())
        for idx, item in enumerate(remaining):
            item.order_index = idx
            session.add(item)

        await session.commit()
        session.expire_all()

        updated = await PostService._get_post_with_relations(session, post_id)
        like_count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        like_count_result = await session.exec(like_count_stmt)
        like_count = int(like_count_result.first() or 0)
        liked_ids = await PostService._get_liked_post_ids(session, [post_id], user_id)
        comment_count_stmt = select(func.count(PostComment.id)).where(PostComment.post_id == post_id)
        comment_count_result = await session.exec(comment_count_stmt)
        comment_count = int(comment_count_result.first() or 0)
        return PostService._to_post_response(
            updated,
            like_count=like_count,
            liked_by_me=post_id in liked_ids,
            comment_count=comment_count,
        )

    @staticmethod
    async def reorder_post_media_assets(
        session: AsyncSession,
        user_id: str,
        post_id: int,
        ordered_media_asset_ids: list[uuid.UUID],
    ) -> PostResponse:
        stmt = select(PostMediaAsset).where(PostMediaAsset.post_id == post_id)
        result = await session.exec(stmt)
        links = list(result.all())
        if not links:
            raise ValidationError("Post has no media assets to reorder")

        current_ids = {link.media_asset_id for link in links}
        requested_ids = set(ordered_media_asset_ids)
        if current_ids != requested_ids:
            raise ValidationError("ordered_media_asset_ids must match exactly all current linked assets")

        link_by_asset_id = {link.media_asset_id: link for link in links}
        for idx, asset_id in enumerate(ordered_media_asset_ids):
            link = link_by_asset_id[asset_id]
            link.order_index = idx
            session.add(link)

        await session.commit()
        session.expire_all()

        updated = await PostService._get_post_with_relations(session, post_id)
        like_count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        like_count_result = await session.exec(like_count_stmt)
        like_count = int(like_count_result.first() or 0)
        liked_ids = await PostService._get_liked_post_ids(session, [post_id], user_id)
        comment_count_stmt = select(func.count(PostComment.id)).where(PostComment.post_id == post_id)
        comment_count_result = await session.exec(comment_count_stmt)
        comment_count = int(comment_count_result.first() or 0)
        return PostService._to_post_response(
            updated,
            like_count=like_count,
            liked_by_me=post_id in liked_ids,
            comment_count=comment_count,
        )

    @staticmethod
    async def list_post_comments(session: AsyncSession, post_id: int) -> list[PostCommentResponse]:
        comments = await PostService._list_post_comments(session, post_id)
        return [PostService._to_post_comment_response(comment) for comment in comments]

    @staticmethod
    async def create_post_comment(
        session: AsyncSession,
        post_id: int,
        user: User,
        request: PostCommentCreateRequest,
    ) -> PostCommentResponse:
        post = await session.get(Post, post_id)
        if not post:
            raise NotFoundError(f"Post with id {post_id} not found")
        if post.status != PostStatus.PUBLISHED:
            raise ValidationError("Comments can only be added to published posts")

        comment = PostComment(
            post_id=post_id,
            author_user_id=user.id,
            content=request.content,
        )
        session.add(comment)
        await session.commit()

        created = await PostService._get_post_comment_entity(
            session=session,
            post_id=post_id,
            comment_id=comment.id if comment.id is not None else 0,
        )
        return PostService._to_post_comment_response(created)

    @staticmethod
    async def update_post_comment(
        session: AsyncSession,
        post_id: int,
        comment_id: int,
        request: PostCommentUpdateRequest,
    ) -> PostCommentResponse:
        comment = await PostService._get_post_comment_entity(session, post_id, comment_id)
        comment.content = request.content
        comment.updated_at = datetime.now(timezone.utc)

        session.add(comment)
        await session.commit()

        updated = await PostService._get_post_comment_entity(session, post_id, comment_id)
        return PostService._to_post_comment_response(updated)

    @staticmethod
    async def delete_post_comment(session: AsyncSession, post_id: int, comment_id: int) -> None:
        comment = await PostService._get_post_comment_entity(session, post_id, comment_id)
        await session.delete(comment)
        await session.commit()

    @staticmethod
    async def like_post(session: AsyncSession, post_id: int, user_id: str) -> PostLikeActionResponse:
        post = await session.get(Post, post_id)
        if not post:
            raise NotFoundError(f"Post with id {post_id} not found")

        like_stmt = select(PostLike).where(
            PostLike.post_id == post_id,
            PostLike.user_id == user_id,
        )
        like_result = await session.exec(like_stmt)
        like = like_result.first()

        if like is None:
            like = PostLike(post_id=post_id, user_id=user_id)
            session.add(like)
            await session.commit()

        count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        count_result = await session.exec(count_stmt)
        like_count = int(count_result.first() or 0)

        return PostLikeActionResponse(post_id=post_id, liked=True, like_count=like_count)

    @staticmethod
    async def unlike_post(session: AsyncSession, post_id: int, user_id: str) -> PostLikeActionResponse:
        post = await session.get(Post, post_id)
        if not post:
            raise NotFoundError(f"Post with id {post_id} not found")

        stmt = select(PostLike).where(
            PostLike.post_id == post_id,
            PostLike.user_id == user_id,
        )
        result = await session.exec(stmt)
        like = result.first()

        if like is not None:
            await session.delete(like)
            await session.commit()

        count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        count_result = await session.exec(count_stmt)
        like_count = int(count_result.first() or 0)

        return PostLikeActionResponse(post_id=post_id, liked=False, like_count=like_count)
