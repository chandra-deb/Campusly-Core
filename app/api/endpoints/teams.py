"""Activity-scoped team API. Responses are validated inside the command boundary."""
from typing import Annotated, Optional
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.params import Depends as DependsParam
from fastapi.routing import APIRoute
from sqlalchemy.exc import DBAPIError
import logging
from sqlmodel.ext.asyncio.session import AsyncSession
from app.ai.client import AIEngineClient
from app.ai.runtime import get_optional_ai_client
from app.api.dependencies.auth import get_current_user
from app.api.dependencies.core import get_session, get_redis
from app.models.user import User
from app.models.enums import TeamStatus
from app.schemas.team_registration import (
    TeamCreate, TeamVersion, TeamAddMembers, AdminAction, TeamResponse,
    MyTeamResponse, TeamListResponse, TeamCandidatesResponse, TeamEventsResponse,
    TeamActivityCancellation, TeamScheduleCorrection, TeamErrorResponse,
)
from app.services.ai_assistant_service import notify_activity_updated
from app.services.team_registration_service import TeamRegistrationService
from app.services.team_activity_commands import TeamActivityCommandService
from app.schemas.activity import ActivityResponse
from app.exceptions import ConflictError, ServiceUnavailableError


class TeamRoute(APIRoute):
    """Keep database diagnostics out of team responses, including debug mode."""
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except DBAPIError:
                logging.getLogger(__name__).exception("Team API database failure")
                raise ServiceUnavailableError("Team registration is temporarily unavailable.",
                    details={"code": "TEAM_SERVICE_UNAVAILABLE", "retriable": True}) from None
        return guarded

router = APIRouter(prefix="/activities/{activity_id}", tags=["Teams"], route_class=TeamRoute,
    responses={status: {"model": TeamErrorResponse} for status in (400, 401, 403, 404, 409, 429, 503)})
Session = Annotated[AsyncSession, Depends(get_session)]
Actor = Annotated[User, Depends(get_current_user)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]


def service(session, actor):
    return TeamRegistrationService(session, actor)


@router.get('/team-candidates', response_model=TeamCandidatesResponse)
async def candidates(activity_id: int, session: Session, actor: Actor,
                     q: str = Query(...), limit: int = Query(20, ge=1, le=50), cache=Depends(get_redis)):
    from app.exceptions import ValidationError
    # Unify all query-content validation on one custom 400 envelope. FastAPI is
    # left to reject only a missing `q` (422); dropping min_length/max_length
    # makes a one-character or over-long query take the same path as a
    # whitespace-only query.
    stripped = q.strip()
    if len(stripped) < 2:
        raise ValidationError('Enter at least two characters.', details={'code': 'TEAM_SEARCH_QUERY_INVALID'})
    if len(stripped) > 100:
        raise ValidationError('Enter at most 100 characters.', details={'code': 'TEAM_SEARCH_QUERY_INVALID'})
    svc = service(session, actor)
    # Validate identity/activity access before spending the account-wide search
    # budget, so callers without access cannot consume or probe the rate limit.
    # load_read() is the same idempotent preflight every team read performs and
    # candidates() reloads clean state internally, so this only repeats a
    # read-only authorization check (no writes or events are duplicated).
    try:
        await svc.load_read(activity_id, administrative=actor.user_type == "ADMIN")
    except ConflictError as exc:
        if (exc.details or {}).get('code') != 'TEAM_PROJECTION_CONFLICT':
            raise
        raise ServiceUnavailableError('Student search is temporarily unavailable.',
            details={'code': 'TEAM_SEARCH_UNAVAILABLE', 'retriable': True}) from None
    from app.services.team_search_rate_limit import limit_candidate_search
    await limit_candidate_search(cache, actor.id)
    return await svc.candidates(activity_id, q, limit)


@router.post('/teams', response_model=TeamResponse, status_code=201)
async def create(activity_id: int, body: TeamCreate, request: Request, session: Session, actor: Actor,
                 key: Key, cache=Depends(get_redis)):
    return await service(session, actor).command(activity_id, 'create', body, key, path=request.url.path, redis_client=cache)


@router.get('/teams/me', response_model=MyTeamResponse)
async def me(activity_id: int, session: Session, actor: Actor):
    return await service(session, actor).me(activity_id)


@router.get('/teams', response_model=TeamListResponse)
async def listing(activity_id: int, session: Session, actor: Actor, status: TeamStatus | None = None,
                  cursor: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    return await service(session, actor).listing(activity_id, status, cursor, limit)


@router.get('/teams/{team_id}', response_model=TeamResponse)
async def detail(activity_id: int, team_id: int, session: Session, actor: Actor):
    return await service(session, actor).detail(activity_id, team_id)


@router.post('/teams/{team_id}/members', response_model=TeamResponse)
async def add(activity_id: int, team_id: int, body: TeamAddMembers, request: Request,
              session: Session, actor: Actor, key: Key, cache=Depends(get_redis)):
    return await service(session, actor).command(activity_id, 'add', body, key,
        path=request.url.path, team_id=team_id, redis_client=cache)


@router.post('/teams/{team_id}/leave', response_model=TeamResponse)
async def leave(activity_id: int, team_id: int, body: TeamVersion, request: Request,
                session: Session, actor: Actor, key: Key, cache=Depends(get_redis)):
    return await service(session, actor).command(activity_id, 'leave', body, key,
        path=request.url.path, team_id=team_id, redis_client=cache)


@router.post('/teams/{team_id}/members/{student_id}/remove', response_model=TeamResponse)
async def remove(activity_id: int, team_id: int, student_id: int, body: TeamVersion, request: Request,
                 session: Session, actor: Actor, key: Key, cache=Depends(get_redis)):
    return await service(session, actor).command(activity_id, 'remove', body, key,
        path=request.url.path, team_id=team_id, target_id=student_id, redis_client=cache)


@router.post('/teams/{team_id}/withdraw', response_model=TeamResponse)
async def withdraw(activity_id: int, team_id: int, body: TeamVersion, request: Request,
                   session: Session, actor: Actor, key: Key, cache=Depends(get_redis)):
    return await service(session, actor).command(activity_id, 'withdraw', body, key,
        path=request.url.path, team_id=team_id, redis_client=cache)


@router.post('/teams/{team_id}/admin-actions', response_model=TeamResponse)
async def admin_action(activity_id: int, team_id: int, body: AdminAction, request: Request,
                       session: Session, actor: Actor, key: Key, cache=Depends(get_redis)):
    return await service(session, actor).command(activity_id, 'admin', body, key,
        path=request.url.path, team_id=team_id, redis_client=cache)


@router.get('/teams/{team_id}/events', response_model=TeamEventsResponse)
async def events(activity_id: int, team_id: int, session: Session, actor: Actor,
                 cursor: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    return await service(session, actor).events(activity_id, team_id, cursor, limit)



@router.post('/cancel', response_model=ActivityResponse)
async def cancel_activity(activity_id: int, body: TeamActivityCancellation, request: Request,
                          session: Session, actor: Actor, key: Key, cache=Depends(get_redis)):
    return await TeamActivityCommandService(session, actor).command(activity_id, 'cancel_activity', body, key,
        path=request.url.path, redis_client=cache)


@router.post('/correct-team-schedule', response_model=ActivityResponse)
async def schedule_correction(
    activity_id: int,
    body: TeamScheduleCorrection,
    request: Request,
    session: Session,
    actor: Actor,
    key: Key,
    cache=Depends(get_redis),
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    response = await TeamActivityCommandService(session, actor).command(
        activity_id, 'schedule_correction', body, key,
        path=request.url.path, redis_client=cache,
    )
    in_tx = getattr(session, "in_transaction", None)
    if callable(in_tx) and in_tx():
        if session.new or session.dirty or session.deleted:
            await session.rollback()
        else:
            await session.commit()
    resolved_ai_client = None if isinstance(ai_client, DependsParam) else ai_client
    await notify_activity_updated(
        activity_id=activity_id,
        reason="team_schedule_corrected",
        ai_client=resolved_ai_client,
    )
    return response


@router.get('/team-events', response_model=TeamEventsResponse)
async def activity_events(activity_id: int, session: Session, actor: Actor,
                          cursor: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    return await service(session, actor).events(activity_id, cursor=cursor, limit=limit)
