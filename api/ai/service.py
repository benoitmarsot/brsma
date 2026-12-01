# Author: benoitmarsot

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import TypeVar
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from ai.dto import Discussion, DiscussionQuery, Message, Page, PageQuery, SavedMessage
from api_errors import Problem
from auth import Principal


DISCUSSION_COLUMNS = "id, title, favorite, created_at"
MESSAGE_COLUMNS = "id, role, content, created_at"
OWNER = "tenant_id = :tenant AND owner_subject = :subject"
_Result = TypeVar("_Result")


def confirmation_message(tool: str, result: Mapping[str, object]) -> str:
    day = datetime.now(timezone.utc).date().isoformat()
    operation = tool.removeprefix("sma_")
    action, _, resource = operation.partition("_")
    name = result.get("name")
    if action in {"create", "update"} and resource in {"account", "household", "sleeve"} and isinstance(name, str):
        return f"{resource.capitalize()} {name} {action}d on {day}."
    if operation in {"import_equity", "import_catalog_equity"}:
        return f"Security {result['symbol']} is registered as of {day}."
    if operation == "post_transaction":
        return f"Ledger {result['type']} transaction {result['id']} posted on {day}."
    if operation == "reverse_transaction":
        return f"Ledger transaction {result['reverses_id']} reversed on {day} (reversal {result['id']})."
    if operation == "record_paper_fill":
        return f"Local paper fill {result['id']} was posted to the paper ledger on {day}. No broker was contacted."
    if operation in {
        "request_paper_approval", "decide_paper_approval", "submit_paper_batch",
        "acknowledge_paper_batch", "cancel_paper_batch",
    }:
        return f"Local paper batch {result['id']}: {result['state']}. No broker was contacted."
    if operation == "preview_rebalance":
        rows = result["results"]
        assert isinstance(rows, list)
        ids = [row["proposal"]["id"] for row in rows if row["status"] == "SUCCEEDED"]
        note = f" Proposal IDs: {', '.join(ids)}." if ids else ""
        return (
            f"Rebalance simulation on {day}: {len(ids)} saved, {len(rows) - len(ids)} failed. "
            f"No cash or orders posted.{note}"
        )
    return f"{operation.replace('_', ' ').capitalize()} completed on {day}."


class DiscussionService:
    def __init__(self, session: Session, principal: Principal) -> None:
        self.session = session
        self.owner = {"tenant": principal.tenant_id, "subject": principal.subject}

    @staticmethod
    def _not_found() -> Problem:
        return Problem(404, "DISCUSSION_NOT_FOUND", "Discussion not found.")

    def list_discussions(self, query: DiscussionQuery) -> Page[Discussion]:
        marker = f"""AND (created_at, id) < (
            SELECT created_at, id FROM core.ai_discussion WHERE {OWNER} AND id = :cursor
        )""" if query.cursor else ""
        favorites = "AND favorite" if query.favorites_only else ""
        empty = """AND title IS NULL AND NOT favorite AND NOT EXISTS (
            SELECT 1 FROM core.ai_message m
            WHERE m.tenant_id = ai_discussion.tenant_id AND m.owner_subject = ai_discussion.owner_subject
                AND m.discussion_id = ai_discussion.id
        )""" if query.empty_only else ""
        rows = self.session.execute(text(f"""
            SELECT {DISCUSSION_COLUMNS} FROM core.ai_discussion
            WHERE {OWNER} {favorites} {empty} {marker}
            ORDER BY created_at DESC, id DESC LIMIT :count
        """), {**self.owner, "cursor": query.cursor, "count": query.limit + 1}).mappings().all()
        items = [Discussion.model_validate(row) for row in rows[:query.limit]]
        return Page(items=items, next_cursor=items[-1].id if len(rows) > query.limit else None)

    def create_discussion(self) -> Discussion:
        with self.session.begin():
            row = self.session.execute(text(f"""
                INSERT INTO core.ai_discussion (tenant_id, owner_subject)
                VALUES (:tenant, :subject) RETURNING {DISCUSSION_COLUMNS}
            """), self.owner).mappings().one()
            return Discussion.model_validate(row)

    def delete_discussion(self, discussion_id: UUID) -> Discussion:
        params = {**self.owner, "discussion": discussion_id}
        with self.session.begin():
            # Lock the parent so no new messages can be inserted during deletion.
            if self.session.execute(text(f"""
                SELECT id FROM core.ai_discussion WHERE {OWNER} AND id = :discussion FOR UPDATE
            """), params).scalar_one_or_none() is None:
                raise self._not_found()
            self.session.execute(text(f"""
                DELETE FROM core.ai_message WHERE {OWNER} AND discussion_id = :discussion
            """), params)
            row = self.session.execute(text(f"""
                DELETE FROM core.ai_discussion WHERE {OWNER} AND id = :discussion RETURNING {DISCUSSION_COLUMNS}
            """), params).mappings().one()
            return Discussion.model_validate(row)

    def set_favorite(self, discussion_id: UUID, favorite: bool) -> Discussion:
        with self.session.begin():
            row = self.session.execute(text(f"""
                UPDATE core.ai_discussion SET favorite = :favorite
                WHERE {OWNER} AND id = :discussion RETURNING {DISCUSSION_COLUMNS}
            """), {**self.owner, "discussion": discussion_id, "favorite": favorite}).mappings().one_or_none()
            if row is None:
                raise self._not_found()
            return Discussion.model_validate(row)

    def list_messages(self, discussion_id: UUID, query: PageQuery) -> Page[Message]:
        params = {**self.owner, "discussion": discussion_id, "cursor": query.cursor, "count": query.limit + 1}
        if self.session.execute(text(f"""
            SELECT 1 FROM core.ai_discussion WHERE {OWNER} AND id = :discussion
        """), params).scalar_one_or_none() is None:
            raise self._not_found()
        marker = f"""AND (created_at, id) < (
            SELECT created_at, id FROM core.ai_message
            WHERE {OWNER} AND discussion_id = :discussion AND id = :cursor
        )""" if query.cursor else ""
        rows = self.session.execute(text(f"""
            SELECT {MESSAGE_COLUMNS} FROM core.ai_message
            WHERE {OWNER} AND discussion_id = :discussion {marker}
            ORDER BY created_at DESC, id DESC LIMIT :count
        """), params).mappings().all()
        items = [Message.model_validate(row) for row in rows[:query.limit]]
        return Page(items=items, next_cursor=items[-1].id if len(rows) > query.limit else None)

    def add_message(self, discussion_id: UUID, content: str) -> SavedMessage:
        params = {**self.owner, "discussion": discussion_id, "content": content}
        with self.session.begin():
            discussion = self.session.execute(text(f"""
                UPDATE core.ai_discussion SET title = COALESCE(title, :title)
                WHERE {OWNER} AND id = :discussion RETURNING {DISCUSSION_COLUMNS}
            """), {**params, "title": " ".join(content.split())[:80]}).mappings().one_or_none()
            if discussion is None:
                raise self._not_found()
            message = self.session.execute(text(f"""
                INSERT INTO core.ai_message (tenant_id, owner_subject, discussion_id, role, content)
                VALUES (:tenant, :subject, :discussion, 'user', :content) RETURNING {MESSAGE_COLUMNS}
            """), params).mappings().one()
            return SavedMessage(
                discussion=Discussion.model_validate(discussion), message=Message.model_validate(message)
            )

    def user_context(self, discussion_id: UUID, message_id: UUID) -> list[str]:
        rows = self.session.execute(text(f"""
            SELECT content FROM core.ai_message
            WHERE {OWNER} AND discussion_id = :discussion AND role = 'user' AND (created_at, id) <= (
                SELECT created_at, id FROM core.ai_message
                WHERE {OWNER} AND discussion_id = :discussion AND id = :message AND role = 'user'
            )
            ORDER BY created_at DESC, id DESC LIMIT 6
        """), {**self.owner, "discussion": discussion_id, "message": message_id}).scalars().all()
        if not rows:
            raise Problem(404, "MESSAGE_NOT_FOUND", "Message not found in this discussion.")
        return list(reversed(rows))

    def add_reply(self, discussion_id: UUID, content: str) -> Message:
        with self.session.begin():
            row = self.session.execute(text(f"""
                INSERT INTO core.ai_message (tenant_id, owner_subject, discussion_id, role, content)
                SELECT tenant_id, owner_subject, id, 'assistant', :content FROM core.ai_discussion
                WHERE {OWNER} AND id = :discussion RETURNING {MESSAGE_COLUMNS}
            """), {**self.owner, "discussion": discussion_id, "content": content}).mappings().one_or_none()
            if row is None:
                raise self._not_found()
            return Message.model_validate(row)

    def record_confirmation(
        self, discussion_id: UUID, operation_id: UUID,
        execute: Callable[[Session], _Result], summarize: Callable[[_Result], str],
    ) -> _Result:
        params = {**self.owner, "discussion": discussion_id, "operation": operation_id}
        with self.session.begin():
            if self.session.execute(text(f"""
                SELECT id FROM core.ai_discussion WHERE {OWNER} AND id = :discussion FOR UPDATE
            """), params).scalar_one_or_none() is None:
                raise self._not_found()
            # Portfolio services own their transactions; savepoints keep their writes and the message atomic.
            with Session(bind=self.session.connection(), join_transaction_mode="create_savepoint") as action_session:
                result = execute(action_session)
            self.session.execute(text("""
                INSERT INTO core.ai_message (id, tenant_id, owner_subject, discussion_id, role, content)
                VALUES (:operation, :tenant, :subject, :discussion, 'system', :content)
                ON CONFLICT (id) DO NOTHING
            """), {**params, "content": summarize(result)})
        return result
