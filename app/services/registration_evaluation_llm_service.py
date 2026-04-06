"""
LiteLLM-backed registration evaluation service.

This service is intentionally independent from worker orchestration so it can be
reused by workers, scripts, or future admin-triggered evaluation endpoints.
"""

from __future__ import annotations

import importlib
import json
import os
from typing import Any, Optional

from pydantic import BaseModel, Field
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.exceptions import NotFoundError, ValidationError
from app.models.activity_registration import ActivityRegistration
from app.models.enums import EvaluationRecommendation


class LLMEvaluationResult(BaseModel):
    """Validated structured result returned by the LLM."""

    score: int = Field(ge=0, le=100)
    recommendation: EvaluationRecommendation
    confidence_score: float = Field(ge=0.0, le=1.0)
    reasoning: str = Field(min_length=3, max_length=1200)


class RegistrationEvaluationLLMService:
    """Helper service for building evaluation input and running LiteLLM."""

    @staticmethod
    async def build_evaluation_input_from_registration(
        session: AsyncSession,
        registration_id: int,
    ) -> dict[str, Any]:
        """
        Build a stable evaluation-input payload from persisted registration data.

        Includes activity context, track schema, and question-answer pairs.
        """
        stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.activity),  # type: ignore[arg-type]
                selectinload(ActivityRegistration.track),  # type: ignore[arg-type]
            )
            .where(ActivityRegistration.id == registration_id)
            .limit(1)
        )
        result = await session.exec(stmt)
        registration = result.first()

        # Defensive unwrap in case a Row-like object is returned by the driver stack.
        if registration is not None and not isinstance(registration, ActivityRegistration):
            try:
                registration = registration[0]
            except Exception:
                pass

        if not registration:
            raise NotFoundError(f"Registration with id {registration_id} not found")

        activity = registration.activity
        track = registration.track
        if not activity or not track:
            raise ValidationError("Registration is missing activity or track relation")

        raw_answers = registration.questionnaire_answers or {}
        if not isinstance(raw_answers, dict):
            raise ValidationError("questionnaire_answers must be an object")

        questionnaire_schema = track.questionnaire_schema or {}
        questions = questionnaire_schema.get("questions", [])
        if not isinstance(questions, list):
            questions = []

        qa_pairs: list[dict[str, Any]] = []
        mapped_ids: set[str] = set()

        for q in questions:
            if not isinstance(q, dict):
                continue
            qid = str(q.get("id") or "").strip()
            if not qid:
                continue

            mapped_ids.add(qid)
            label = (
                q.get("label")
                or q.get("question")
                or q.get("title")
                or qid
            )
            qa_pairs.append(
                {
                    "id": qid,
                    "question": str(label),
                    "type": q.get("type"),
                    "required": bool(q.get("required", False)),
                    "answer": raw_answers.get(qid),
                }
            )

        # Preserve answers that do not map cleanly to schema ids.
        for key, value in raw_answers.items():
            skey = str(key)
            if skey in mapped_ids:
                continue
            qa_pairs.append(
                {
                    "id": skey,
                    "question": skey,
                    "type": "unknown",
                    "required": False,
                    "answer": value,
                }
            )

        return {
            "registration": {
                "id": registration.id,
                "activity_id": registration.activity_id,
                "student_id": registration.student_id,
                "track_id": registration.track_id,
                "status": registration.status.value,
                "submitted_at": (
                    registration.questionnaire_submitted_at or registration.registered_at
                ).isoformat(),
            },
            "activity": {
                "id": activity.id,
                "title": activity.title,
                "description": activity.description,
                "category": activity.category,
                "type": activity.type.value,
            },
            "track": {
                "id": track.id,
                "name": track.name,
                "description": track.description,
                "requires_approval": track.requires_approval,
            },
            "qa_pairs": qa_pairs,
            "questionnaire_schema": questionnaire_schema,
        }

    @staticmethod
    async def evaluate_with_litellm(
        evaluation_input: dict[str, Any],
        model_name: Optional[str] = None,
        evaluation_instructions: Optional[str] = None,
    ) -> LLMEvaluationResult:
        """
        Evaluate candidate answers with LiteLLM and return validated structured output.
        """
        try:
            litellm_module = importlib.import_module("litellm")
            acompletion = getattr(litellm_module, "acompletion")
        except Exception as exc:  # pragma: no cover - depends on runtime env
            raise ValidationError(
                "LiteLLM is not available in the active environment. "
                "Install it in the project environment first."
            ) from exc

        model = model_name or settings.AI_EVALUATION_MODEL
        if model.startswith("openai/") and not os.environ.get("OPENAI_API_KEY"):
            if settings.OPENAI_API_KEY:
                os.environ["OPENAI_API_KEY"] = settings.OPENAI_API_KEY

        messages = RegistrationEvaluationLLMService._build_messages(
            evaluation_input=evaluation_input,
            evaluation_instructions=evaluation_instructions,
        )

        completion = await acompletion(
            model=model,
            messages=messages,
            temperature=settings.AI_EVALUATION_TEMPERATURE,
            max_tokens=settings.AI_EVALUATION_MAX_TOKENS,
            timeout=settings.AI_EVALUATION_TIMEOUT_SECONDS,
            response_format={"type": "json_object"},
        )

        choice = completion.choices[0]
        content = RegistrationEvaluationLLMService._normalize_message_content(
            choice.message.content
        )
        payload = RegistrationEvaluationLLMService._parse_json_payload(content)

        try:
            return LLMEvaluationResult.model_validate(payload)
        except Exception as exc:
            raise ValidationError(
                "LiteLLM response did not match evaluation schema"
            ) from exc

    @staticmethod
    def _build_messages(
        evaluation_input: dict[str, Any],
        evaluation_instructions: Optional[str] = None,
    ) -> list[dict[str, str]]:
        criteria = (
            "Scoring criteria: Evaluate the applicant on a scale of 0 to 100 "
            "based on how strongly their answers align with the activity's "
            "description, goals, and the specific questions asked. "
            "Give higher points for thorough, highly-relevant answers, and penalize low-effort answers."
        )
        system_prompt = (
            "You are an admissions evaluator for campus activities. "
            "You must be strict, consistent, and return only valid JSON."
        )
        
        instructions_text = (
            f"\nSpecial Instructions from Activity President:\n{evaluation_instructions}\n"
            if evaluation_instructions
            else ""
        )

        user_prompt = (
            "Evaluate this registration application and return strict JSON.\n\n"
            f"{criteria}\n"
            f"{instructions_text}\n"
            "Decision policy:\n"
            "- APPROVE if score >= 70\n"
            "- REJECT if score < 50\n"
            "- HOLD otherwise\n\n"
            "Required output JSON schema:\n"
            "{\n"
            '  "score": integer 0..100,\n'
            '  "recommendation": "APPROVE" | "REJECT" | "HOLD",\n'
            '  "confidence_score": number 0..1,\n'
            '  "reasoning": string\n'
            "}\n\n"
            "Application context JSON:\n"
            f"{json.dumps(evaluation_input, ensure_ascii=False, indent=2)}"
        )

        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    @staticmethod
    def _normalize_message_content(content: Any) -> str:
        if isinstance(content, str):
            return content.strip()

        if isinstance(content, list):
            text_parts: list[str] = []
            for item in content:
                if isinstance(item, dict):
                    text = item.get("text")
                    if isinstance(text, str):
                        text_parts.append(text)
                elif isinstance(item, str):
                    text_parts.append(item)
            return "\n".join(text_parts).strip()

        return str(content).strip()

    @staticmethod
    def _parse_json_payload(content: str) -> dict[str, Any]:
        if not content:
            raise ValidationError("LiteLLM returned an empty response")

        cleaned = content.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()

        try:
            payload = json.loads(cleaned)
            if isinstance(payload, dict):
                return payload
        except json.JSONDecodeError:
            pass

        first_brace = cleaned.find("{")
        last_brace = cleaned.rfind("}")
        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            candidate = cleaned[first_brace:last_brace + 1]
            try:
                payload = json.loads(candidate)
                if isinstance(payload, dict):
                    return payload
            except json.JSONDecodeError:
                pass

        raise ValidationError("Unable to parse JSON from LiteLLM response")
