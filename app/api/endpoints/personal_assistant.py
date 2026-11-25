"""Private president-only assistant endpoints for the local prototype."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import require_president_of_org
from app.api.dependencies.core import get_session
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.services import personal_assistant as assistant

router = APIRouter(
    prefix="/organizations/{org_id}/personal-assistant/v1",
    tags=["Personal assistant"],
    dependencies=[Depends(assistant.require_local_assistant)],
)
President = Annotated[tuple[Student, OrganizationRole, Organization], Depends(require_president_of_org)]
Session = Annotated[AsyncSession, Depends(get_session)]


class Prompt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    prompt: str
    turn_id: UUID | None = None


async def read_json(request: Request, schema: type[BaseModel]):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > assistant.MAX_BODY_BYTES:
            raise HTTPException(413, "Request is too large")
        body.extend(chunk)
    try:
        return schema.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, "Invalid assistant request") from None


async def recheck_president(session: AsyncSession, actor_id: int, org_id: int) -> None:
    role = (await session.exec(
        select(OrganizationRole.id)
        .join(Student, Student.id == OrganizationRole.student_id)
        .join(User, User.id == Student.user_id)
        .where(OrganizationRole.active_presidency(actor_id, org_id), User.is_active.is_(True))
    )).first()
    if role is None:
        raise HTTPException(403, "President access required")


@router.get("")
async def access(president: President, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"available": True}


@router.post("/reply")
async def reply(org_id: int, president: President, session: Session, request: Request, response: Response):
    data = await read_json(request, Prompt)
    prompt = data.prompt.strip()
    if not prompt or len(prompt.encode()) > assistant.MAX_PROMPT_BYTES:
        raise HTTPException(422, "Invalid assistant prompt")
    actor_id = president[0].id
    await session.rollback()
    text = await assistant.reply_while_connected(request, actor_id, org_id, prompt)
    await recheck_president(session, actor_id, org_id)
    response.headers["Cache-Control"] = "no-store"
    result = {"reply": text}
    if data.turn_id is not None:
        result["turn_id"] = str(data.turn_id)
    return result
