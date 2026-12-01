# Author: benoitmarsot

from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator

from accounts.dto import NamedResourceCreate


class Discussion(BaseModel):
    id: UUID
    title: str | None
    favorite: bool
    created_at: AwareDatetime


class Message(BaseModel):
    id: UUID
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: AwareDatetime


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Annotated[
        str, StringConstraints(min_length=1, max_length=4000, pattern=r"^[^\x00]+$")
    ]

    @field_validator("content")
    @classmethod
    def require_nonblank_content(cls, content: str) -> str:
        if not content.strip():
            raise ValueError("Message cannot be blank.")
        return content


class FavoriteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    favorite: StrictBool


class SavedMessage(BaseModel):
    discussion: Discussion
    message: Message


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    next_cursor: UUID | None


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: Annotated[int, Field(ge=1, le=50)] = 20
    cursor: UUID | None = None


class DiscussionQuery(PageQuery):
    favorites_only: bool = False
    empty_only: bool = False


Effort = Literal["low", "medium", "high"]


class ModelOption(BaseModel):
    id: str
    label: str
    model_id: str
    model_label: str
    effort: Effort
    workflows_enabled: bool = False


class ReplyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: UUID
    model: Annotated[str, Field(min_length=1, max_length=64)]


class SleeveProposal(BaseModel):
    account_id: UUID
    name: str
    confirmation: str


class Reply(BaseModel):
    message: Message
    sleeve_proposal: SleeveProposal | None = None


class ConfirmSleeveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation: Annotated[str, Field(min_length=1, max_length=2048)]


class SleeveApproval(BaseModel):
    tenant_id: UUID
    subject: str
    discussion_id: UUID
    account_id: UUID
    payload: NamedResourceCreate
    operation_id: UUID
