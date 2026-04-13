"""Service layer for social posts MVP."""

from datetime import datetime, timezone
import re
from typing import Optional

from sqlalchemy import and_, func
from sqlalchemy.orm import selectinload
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.enums import PostStatus, PostType
from app.models.enums import RegistrationStatus
from app.models.organization import Organization
from app.models.post import Post
from app.models.post_activity_tag import PostActivityTag
from app.models.post_like import PostLike
from app.models.user import User
from app.schemas.post import (
    OrganizationPostCreateRequest,
    PostCreateRequest,
    PostLinkedActivityInfo,
    PostLikeActionResponse,
    PostListFilters,
    PostListResponse,
    RecentRegisteredActivityResponse,
    PostOrganizationInfo,
    PostResponse,
    PostAuthorInfo,
    PostUpdateRequest,
)


class PostService:
    """Business logic for social post operations."""

    SUMMARY_MAX_LENGTH = 220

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
    async def _get_post_with_relations(session: AsyncSession, post_id: int) -> Post:
        stmt = (
            select(Post)
            .options(
                selectinload(Post.author).selectinload(User.student),
                selectinload(Post.organization),
                selectinload(Post.activity_tags)
                .selectinload(PostActivityTag.activity)
                .selectinload(Activity.organization),
            )
            .where(Post.id == post_id)
        )
        result = await session.exec(stmt)
        post = result.first()
        if not post:
            raise NotFoundError(f"Post with id {post_id} not found")
        return post

    @staticmethod
    async def get_post_entity(session: AsyncSession, post_id: int) -> Post:
        """Fetch a post ORM entity with relationships for permission checks."""
        return await PostService._get_post_with_relations(session, post_id)

    @staticmethod
    def _validate_content_length(post_type: PostType, content: str) -> None:
        if post_type == PostType.BLOG and len(content) > 10000:
            raise ValidationError("Blog content must be at most 10000 characters")
        if post_type in (PostType.NOTICE, PostType.RECAP) and len(content) > 5000:
            raise ValidationError("Notice/recap content must be at most 5000 characters")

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
    def _to_post_response(post: Post, like_count: int, liked_by_me: bool) -> PostResponse:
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

        if not post.author:
            author = PostAuthorInfo(user_id=post.author_user_id, name="Unknown")
        else:
            author = PostAuthorInfo(user_id=post.author.id, name=post.author.name)

        org = None
        if post.organization:
            assert post.organization.id is not None, "Organization ID should exist for persisted organization"
            org = PostOrganizationInfo(
                id=post.organization.id,
                name=post.organization.name,
                logo_url=post.organization.logo_url,
            )

        return PostResponse(
            id=post.id if post.id is not None else 0,
            post_type=post.post_type,
            title=post.title,
            summary=post.summary,
            content=post.content,
            cover_image_url=post.cover_image_url,
            status=post.status,
            organization=org,
            author=author,
            linked_activities=linked_activities,
            like_count=like_count,
            liked_by_me=liked_by_me,
            published_at=post.published_at,
            created_at=post.created_at,
            updated_at=post.updated_at,
        )

    @staticmethod
    async def create_blog_post(
        session: AsyncSession,
        user: User,
        request: PostCreateRequest,
    ) -> PostResponse:
        PostService._validate_content_length(request.post_type, request.content)
        generated_summary = PostService._generate_summary(request.content)

        post = Post(
            author_user_id=user.id,
            updated_by_user_id=user.id,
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
        return PostService._to_post_response(post, like_count=0, liked_by_me=False)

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
        return PostService._to_post_response(post, like_count=0, liked_by_me=False)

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
    ) -> PostResponse:
        post = await PostService._get_post_with_relations(session, post_id)

        like_count_stmt = select(func.count(PostLike.id)).where(PostLike.post_id == post_id)
        like_count_result = await session.exec(like_count_stmt)
        like_count = int(like_count_result.first() or 0)

        liked_stmt = select(PostLike.id).where(
            PostLike.post_id == post_id,
            PostLike.user_id == current_user_id,
        )
        liked_result = await session.exec(liked_stmt)
        liked_by_me = liked_result.first() is not None

        return PostService._to_post_response(post, like_count=like_count, liked_by_me=liked_by_me)

    @staticmethod
    async def list_posts(
        session: AsyncSession,
        user: User,
        skip: int,
        limit: int,
        filters: PostListFilters,
    ) -> PostListResponse:
        clauses = [Post.status == PostStatus.PUBLISHED]

        if filters.post_type:
            clauses.append(Post.post_type == filters.post_type)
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

        where_clause = and_(*clauses)

        total_stmt = select(func.count(Post.id)).where(where_clause)
        total_result = await session.exec(total_stmt)
        total = int(total_result.first() or 0)

        stmt = (
            select(Post)
            .options(
                selectinload(Post.author),
                selectinload(Post.organization),
                selectinload(Post.activity_tags)
                .selectinload(PostActivityTag.activity)
                .selectinload(Activity.organization),
            )
            .where(where_clause)
            .order_by(col(Post.published_at).desc(), col(Post.id).desc())
            .offset(skip)
            .limit(limit)
        )
        result = await session.exec(stmt)
        posts = list(result.all())

        post_ids = [p.id for p in posts if p.id is not None]
        like_count_map = await PostService._get_like_counts(session, post_ids)
        liked_post_ids = await PostService._get_liked_post_ids(session, post_ids, user.id)

        items = [
            PostService._to_post_response(
                post,
                like_count=like_count_map.get(post.id or 0, 0),
                liked_by_me=(post.id or 0) in liked_post_ids,
            )
            for post in posts
        ]

        return PostListResponse(
            items=items,
            total=total,
            skip=skip,
            limit=limit,
            has_next=(skip + len(items)) < total,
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

        return PostService._to_post_response(updated, like_count, post_id in liked_ids)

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
        return PostService._to_post_response(published, like_count=0, liked_by_me=post_id in liked_ids)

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
        return PostService._to_post_response(archived, like_count=like_count, liked_by_me=post_id in liked_ids)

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
