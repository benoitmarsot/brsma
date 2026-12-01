# Author: benoitmarsot

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import TypeVar
from uuid import UUID

from itsdangerous import BadData
from pydantic import AwareDatetime, BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from accounts.repository import AccountRepository
from api_dependencies import cursor_serializer
from api_errors import Problem
from auth import Principal


_Result = TypeVar("_Result", bound=BaseModel)


class _Cursor(BaseModel):
    tenant_id: UUID
    collection: str
    created_at: AwareDatetime
    id: UUID


class PortfolioStore:
    def __init__(
        self, session: Session, principal: Principal, request_id: str, *, audit_context: dict[str, object] | None = None,
    ) -> None:
        self.session = session
        self.principal = principal
        self.request_id = request_id
        self.accounts = AccountRepository(session, principal.tenant_id)
        self.audit_context = audit_context

    def execute(self, sql: str, **params: object):
        return self.session.execute(text(sql), {**params, "tenant": self.principal.tenant_id})

    def post(
        self, path: str, key: str, body: BaseModel, result_type: type[_Result],
        create: Callable[[], _Result], *, status: int = 201,
    ) -> _Result:
        canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        actor = self.principal.subject
        with self.session.begin():
            if not self.accounts.reserve_create(actor, key, digest, path=path):
                replay = self.accounts.find_create(actor, key, path=path)
                if replay["request_hash"] != digest:
                    raise Problem(409, "IDEMPOTENCY_CONFLICT", "The key was already used with a different body.")
                if replay["response_body"] is None:
                    raise Problem(409, "REQUEST_IN_PROGRESS", "Retry this request with the same key.")
                return result_type.model_validate(replay["response_body"])
            result = create()
            self.accounts.complete_create(actor, key, result.model_dump_json(), path=path, status=status)
            return result

    def audit(
        self, resource_type: str, resource_id: UUID, action: str, *,
        before: BaseModel | None = None, after: BaseModel, account_id: UUID | None = None,
    ) -> None:
        changes = json.dumps({
            "before": before.model_dump(mode="json") if before is not None else None,
            "after": after.model_dump(mode="json"),
            **({"source": self.audit_context} if self.audit_context is not None else {}),
        })
        self.accounts.audit(
            self.principal.subject, self.request_id, action, changes,
            resource_type=resource_type, resource_id=resource_id, account_id=account_id,
        )

    def page(
        self, collection: str, sql: str, result_type: type[_Result], limit: int,
        cursor: str | None, **params: object,
    ) -> tuple[list[_Result], str | None]:
        serializer = cursor_serializer("portfolio-page-v1")
        tenant = self.principal.tenant_id
        after_time: datetime | None = None
        after_id: UUID | None = None
        if cursor:
            try:
                mark = _Cursor.model_validate(serializer.loads(cursor))
            except (BadData, ValidationError) as exc:
                raise Problem(422, "INVALID_CURSOR", "Invalid list cursor.") from exc
            if (mark.tenant_id, mark.collection) != (tenant, collection):
                raise Problem(422, "INVALID_CURSOR", "Invalid list cursor.")
            after_time, after_id = mark.created_at, mark.id
        rows = self.execute(sql + """
            AND (CAST(:after_time AS timestamptz) IS NULL OR (created_at, id) > (:after_time, :after_id))
            ORDER BY created_at, id LIMIT :limit
        """, after_time=after_time, after_id=after_id, limit=limit + 1, **params).mappings().all()
        items = [result_type.model_validate(dict(row)) for row in rows[:limit]]
        if len(rows) <= limit:
            return items, None
        last = rows[limit - 1]
        marker = _Cursor(tenant_id=tenant, collection=collection, created_at=last["created_at"], id=last["id"])
        return items, serializer.dumps(marker.model_dump(mode="json"))
