# Author: benoitmarsot

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from itsdangerous import BadData
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import OperationalError
from starlette.concurrency import run_in_threadpool

from ai.controller import AssistantPrincipal, _load_history, _save_reply
from ai.dto import ReplyInput
from ai.limits import rate_limit
from ai.model import available_models, workflows_enabled
from ai.workflow import Approval, commit, generate_workflow, load_skills
from api_dependencies import portfolio_confirmation_serializer
from api_errors import Problem
from ledger.dto import TradeDate


router = APIRouter(prefix="/api/v1/ai", tags=["assistant workflow"])
_LOG = logging.getLogger(__name__)
_active: set[tuple[UUID, str]] = set()


class ChatInput(ReplyInput):
    discussion_id: UUID
    account_id: UUID | None = None
    local_date: TradeDate | None = None


class ConfirmInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation: Annotated[str, Field(min_length=1, max_length=160000)]


def _require_workflows() -> None:
    if not workflows_enabled():
        raise Problem(403, "WORKFLOWS_DISABLED", "Portfolio workflows are not enabled on this deployment.")


@router.post("/chat")
async def chat(payload: ChatInput, request: Request, principal: AssistantPrincipal) -> StreamingResponse:
    _require_workflows()
    rate_limit(principal, "chat", 12, 60)
    if payload.model not in {option.id for option in available_models()}:
        raise Problem(422, "MODEL_NOT_AVAILABLE", "Choose a configured model and effort preset.")
    actor = principal.tenant_id, principal.subject
    request_id: str = request.state.request_id
    history = await run_in_threadpool(_load_history, principal, payload.discussion_id, payload.message_id)
    skills = await run_in_threadpool(load_skills, principal)
    if actor in _active or len(_active) >= 16:
        raise Problem(429, "WORKFLOWS_BUSY", "A workflow is already running or the server is busy.")

    async def stream() -> AsyncIterator[str]:
        if actor in _active or len(_active) >= 16:
            error = {"code": "WORKFLOWS_BUSY", "detail": "A workflow is already running or the server is busy.",
                     "request_id": request_id}
            yield f"event: error\ndata: {json.dumps(error)}\n\n"
            return
        _active.add(actor)
        events: asyncio.Queue[tuple[str, object] | None] = asyncio.Queue()

        def emit(event: str, data: object) -> None:
            events.put_nowait((event, data))

        async def run() -> None:
            try:
                content, sources, proposal = await generate_workflow(
                    payload.model, history, skills, principal, payload.discussion_id, request_id, payload.account_id, emit,
                    local_date=payload.local_date,
                )
                if sources:
                    references = [
                        f"- [{source.label}](#account={source.account_id})" if source.account_id else f"- {source.label}"
                        for source in sources
                    ]
                    notes = "\n\nSources:\n" + "\n".join(
                        f"{reference} (source {source.number}; "
                        f"{'ledger version ' + str(source.ledger_version) if source.ledger_version is not None else source.observed_at.isoformat()}"
                        f"{'; partial page' if source.partial else ''})"
                        for reference, source in zip(references, sources, strict=True)
                    )
                    content = content[:4000 - len(notes)] + notes
                saved = await run_in_threadpool(_save_reply, principal, payload.discussion_id, content)
                if proposal:
                    emit("confirmation_required", proposal.model_dump(mode="json"))
                emit("answer", saved.model_dump(mode="json"))
            except Problem as exc:
                emit("error", {"code": exc.code, "detail": str(exc), "request_id": request_id})
            except OperationalError:
                emit("error", {"code": "DATABASE_UNAVAILABLE", "request_id": request_id})
            except Exception as exc:
                _LOG.error("Unexpected workflow failure: request=%s type=%s", request_id, type(exc).__name__)
                emit("error", {"code": "WORKFLOW_FAILED", "request_id": request_id})
            finally:
                events.put_nowait(None)

        task = asyncio.create_task(run())
        try:
            while (item := await events.get()) is not None:
                event, data = item
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True)}\n\n"
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            _active.discard(actor)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@router.post("/discussions/{discussion_id}/confirm-operation")
def confirm(
    discussion_id: UUID, payload: ConfirmInput, request: Request, principal: AssistantPrincipal,
) -> dict[str, object]:
    _require_workflows()
    rate_limit(principal, "confirm", 12, 60)
    try:
        approval = Approval.model_validate(portfolio_confirmation_serializer().loads(payload.confirmation, max_age=600))
    except (BadData, ValidationError):
        raise Problem(422, "INVALID_CONFIRMATION", "The operation confirmation is invalid or has expired.") from None
    if (approval.tenant_id, approval.subject, approval.discussion_id) != (
        principal.tenant_id, principal.subject, discussion_id,
    ):
        raise Problem(403, "CONFIRMATION_NOT_ALLOWED", "This confirmation belongs to another discussion or user.")
    return commit(principal, request.state.request_id, approval)
