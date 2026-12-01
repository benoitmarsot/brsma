# Author: benoitmarsot

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from itsdangerous import BadData
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from accounts.dto import SleeveResponse
from ai.dto import (
    ConfirmSleeveInput, Discussion, DiscussionQuery, FavoriteInput, Message, MessageInput, ModelOption,
    Page, PageQuery, Reply, ReplyInput, SavedMessage, SleeveApproval, SleeveProposal,
)
from ai.limits import rate_limit
from ai.model import available_models, generate_reply, workflows_enabled
from ai.service import DiscussionService, confirmation_message
from api_dependencies import DatabaseSession, sleeve_confirmation_serializer
from api_errors import Problem
from auth import Principal, can_use_assistant
from portfolio_tools.accounts import create_sleeve


router = APIRouter(prefix="/api/v1/ai/discussions", tags=["assistant"])
AssistantPrincipal = Annotated[Principal, Depends(can_use_assistant)]


def _service(
    session: DatabaseSession, principal: AssistantPrincipal,
) -> DiscussionService:
    return DiscussionService(session, principal)


Discussions = Annotated[DiscussionService, Depends(_service)]


@router.get("/models", dependencies=[Depends(can_use_assistant)])
def list_models() -> list[ModelOption]:
    return available_models()


@router.get("")
def list_discussions(service: Discussions, query: Annotated[DiscussionQuery, Query()]) -> Page[Discussion]:
    return service.list_discussions(query)


@router.post("", status_code=201)
def create_discussion(service: Discussions) -> Discussion:
    return service.create_discussion()


@router.delete("/{discussion_id}")
def delete_discussion(discussion_id: UUID, service: Discussions) -> Discussion:
    return service.delete_discussion(discussion_id)


@router.patch("/{discussion_id}/favorite")
def set_favorite(discussion_id: UUID, payload: FavoriteInput, service: Discussions) -> Discussion:
    return service.set_favorite(discussion_id, payload.favorite)


@router.get("/{discussion_id}/messages")
def list_messages(
    discussion_id: UUID, service: Discussions, query: Annotated[PageQuery, Query()],
) -> Page[Message]:
    return service.list_messages(discussion_id, query)


@router.post("/{discussion_id}/messages", status_code=201)
def add_message(discussion_id: UUID, payload: MessageInput, service: Discussions) -> SavedMessage:
    return service.add_message(discussion_id, payload.content)


def _load_history(principal: Principal, discussion_id: UUID, message_id: UUID) -> list[str]:
    from database import SessionLocal

    with SessionLocal() as session:
        return DiscussionService(session, principal).user_context(discussion_id, message_id)


def _save_reply(principal: Principal, discussion_id: UUID, content: str) -> Message:
    from database import SessionLocal

    with SessionLocal() as session:
        return DiscussionService(session, principal).add_reply(discussion_id, content)


@router.post("/{discussion_id}/reply")
async def reply(discussion_id: UUID, payload: ReplyInput, request: Request, principal: AssistantPrincipal) -> Reply:
    if workflows_enabled():
        raise Problem(409, "WORKFLOW_REQUIRED", "Use the streaming chat endpoint for this deployment.")
    rate_limit(principal, "legacy-chat", 12, 60)
    history = await run_in_threadpool(_load_history, principal, discussion_id, payload.message_id)
    content, proposed = await generate_reply(
        payload.model, history, can_write_accounts="accounts:write" in principal.scopes,
        request_id=request.state.request_id,
    )
    proposal = None
    if proposed is not None:
        account_id, sleeve = proposed
        approval = SleeveApproval(
            tenant_id=principal.tenant_id, subject=principal.subject, discussion_id=discussion_id,
            account_id=account_id, payload=sleeve, operation_id=uuid4(),
        )
        proposal = SleeveProposal(
            account_id=account_id, name=sleeve.name,
            confirmation=sleeve_confirmation_serializer().dumps(approval.model_dump(mode="json")),
        )
    saved = await run_in_threadpool(_save_reply, principal, discussion_id, content)
    return Reply(message=saved, sleeve_proposal=proposal)


@router.post("/{discussion_id}/confirm-sleeve")
def confirm_sleeve(
    discussion_id: UUID, payload: ConfirmSleeveInput, request: Request, principal: AssistantPrincipal,
    service: Discussions,
) -> SleeveResponse:
    try:
        approval = SleeveApproval.model_validate(sleeve_confirmation_serializer().loads(payload.confirmation, max_age=600))
    except (BadData, ValidationError):
        raise Problem(422, "INVALID_CONFIRMATION", "The sleeve confirmation is invalid or has expired.") from None
    if (approval.tenant_id, approval.subject, approval.discussion_id) != (
        principal.tenant_id, principal.subject, discussion_id,
    ):
        raise Problem(403, "CONFIRMATION_NOT_ALLOWED", "This sleeve confirmation belongs to another discussion or user.")
    return service.record_confirmation(
        discussion_id, approval.operation_id,
        lambda session: create_sleeve(
            session, principal, request.state.request_id, approval.account_id, approval.payload, str(approval.operation_id),
        ),
        lambda sleeve: confirmation_message("sma_create_sleeve", sleeve.model_dump(mode="json")),
    )
