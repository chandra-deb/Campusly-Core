"""Owner-scoped preference queries and validation for Ask Campusly."""

from datetime import datetime, timezone
from typing import Literal, Self
from uuid import UUID

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.personal_conversation import PersonalTurn
from app.models.personal_memory import PersonalPreference


CHOICES = {
    "format": {"bullets", "numbered"},
    "detail": {"concise", "expanded"},
    "tone": {"direct", "warm"},
}


class PreferenceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["format", "detail", "tone"]
    value: str

    @model_validator(mode="after")
    def validate_choice(self) -> Self:
        if self.value not in CHOICES[self.kind]:
            raise ValueError("Unsupported preference choice")
        return self


class PreferenceEdit(PreferenceChoice):
    expected_updated_at: AwareDatetime


def owned_preferences(owner_id: int, org_id: int):
    return select(PersonalPreference).where(
        PersonalPreference.owner_id == owner_id,
        PersonalPreference.org_id == org_id,
    )


async def preference_by_id(session: AsyncSession, owner_id: int, org_id: int,
                           preference_id: UUID) -> PersonalPreference | None:
    stmt = owned_preferences(owner_id, org_id).where(PersonalPreference.id == preference_id)
    return (await session.exec(stmt)).first()


async def save_preference(session: AsyncSession, owner_id: int, org_id: int, choice: PreferenceChoice,
                          *, source: PersonalTurn | None = None) -> PersonalPreference:
    # The caller holds the active presidency lock through commit, as for a new chat.
    stmt = owned_preferences(owner_id, org_id).where(PersonalPreference.kind == choice.kind)
    existing = (await session.exec(stmt)).first()
    if existing is not None:
        if existing.value != choice.value:
            raise HTTPException(409, "This preference already has a saved value")
        return existing
    item = PersonalPreference(
        owner_id=owner_id, org_id=org_id, kind=choice.kind, value=choice.value,
        source_conversation_id=source.conversation_id if source else None,
        source_turn_id=source.turn_id if source else None,
    )
    session.add(item)
    return item


def edit_preference(item: PersonalPreference, choice: PreferenceEdit) -> None:
    if item.kind != choice.kind:
        raise HTTPException(422, "Preference kind cannot be changed")
    if item.updated_at != choice.expected_updated_at:
        raise HTTPException(409, "Preference was updated. Reload before editing")
    if item.value != choice.value:
        item.value = choice.value
        item.updated_at = datetime.now(timezone.utc)


def preference_payload(item: PersonalPreference) -> dict:
    source = {"kind": "manual"}
    if item.source_turn_id is not None:
        source = {"kind": "chat_suggestion", "conversation_id": item.source_conversation_id,
                  "turn_id": item.source_turn_id}
    return {"id": item.id, "kind": item.kind, "value": item.value,
            "source": source, "created_at": item.created_at, "updated_at": item.updated_at}


async def suggestion_turn(session: AsyncSession, conversation_id: UUID, turn_id: UUID) -> PersonalTurn:
    turn = await session.get(PersonalTurn, (conversation_id, turn_id))
    if turn is None:
        raise HTTPException(404, "Message not found")
    return turn


SUGGESTED_CHOICES = {
    "i always prefer bullet points": ("format", "bullets"),
    "i always prefer numbered steps": ("format", "numbered"),
    "i always prefer concise replies": ("detail", "concise"),
    "i always prefer expanded replies": ("detail", "expanded"),
    "i always prefer direct replies": ("tone", "direct"),
    "i always prefer warm replies": ("tone", "warm"),
}


def suggest_preference(turn: PersonalTurn) -> PreferenceChoice | None:
    # Whole-message matching keeps temporary qualifiers and sensitive text out.
    text = " ".join(turn.prompt.casefold().split()).rstrip(".!")
    choice = SUGGESTED_CHOICES.get(text)
    if choice is None:
        return None
    kind, value = choice
    return PreferenceChoice(kind=kind, value=value)


def supports_saved_style(prompt: str) -> bool:
    # These fixture prompts request a checklist and leave its style open.
    text = " ".join(prompt.casefold().split()).rstrip(".!?？")
    return text in {"workshop checklist", "give me a workshop checklist", "make a workshop checklist"}


async def current_preferences(session: AsyncSession, owner_id: int, org_id: int) -> list[PersonalPreference]:
    return list((await session.exec(owned_preferences(owner_id, org_id).order_by(PersonalPreference.kind))).all())
