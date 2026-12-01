# Author: benoitmarsot

import json
from decimal import Decimal
from uuid import UUID

from pydantic import ValidationError

from api_errors import Problem
from portfolio.common import PortfolioStore
from portfolio.config_dto import (
    Assignment, AssignmentCreate, Draft, ModelCreate, ModelPatch, ModelRecord, Page, Publish,
    Restriction, RestrictionCreate, RestrictionPatch, VersionDetail, VersionRecord,
)


MODELS_PATH = "/api/v1/models"
RESTRICTIONS_PATH = "/api/v1/accounts/{account_id}/restrictions"
ASSIGNMENTS_PATH = "/api/v1/accounts/{account_id}/sleeves/{sleeve_id}/model-assignments"
_ASSIGNMENT_DETAILS = """
    SELECT a.*, v.model_id, v.version_number AS model_version_number, m.name AS model_name
    FROM core.model_assignment AS a
    JOIN core.model_version AS v ON v.tenant_id = a.tenant_id AND v.id = a.model_version_id
    JOIN core.model AS m ON m.tenant_id = v.tenant_id AND m.id = v.model_id
    WHERE a.tenant_id = :tenant AND a.account_id = :account AND a.sleeve_id = :sleeve
"""


class PortfolioConfig(PortfolioStore):
    def _account(self, account_id: UUID, *, write: bool = False) -> None:
        row = self.accounts.find(account_id, lock=write)
        if row is None:
            raise Problem(404, "ACCOUNT_NOT_FOUND", "Account not found.")
        if write and row["status"] != "ACTIVE":
            raise Problem(409, "ACCOUNT_ARCHIVED", "The account is archived.")

    def _sleeve(self, account_id: UUID, sleeve_id: UUID, *, write: bool = False) -> None:
        self._account(account_id, write=write)
        row = self.accounts.find_sleeve(account_id, sleeve_id)
        if row is None:
            raise Problem(404, "SLEEVE_NOT_FOUND", "Sleeve not found.")
        if write and row["status"] != "ACTIVE":
            raise Problem(409, "SLEEVE_ARCHIVED", "The sleeve is archived.")

    @staticmethod
    def _version(current: int, expected: int) -> None:
        if current != expected:
            raise Problem(412, "VERSION_MISMATCH", "The resource has changed. Fetch its current ETag.")

    def model(self, model_id: UUID, *, lock: bool = False) -> ModelRecord:
        row = self.execute(
            "SELECT * FROM core.model WHERE tenant_id = :tenant AND id = :model"
            + (" FOR UPDATE" if lock else ""), model=model_id,
        ).mappings().one_or_none()
        if row is None:
            raise Problem(404, "MODEL_NOT_FOUND", "Model not found.")
        return ModelRecord.model_validate(dict(row))

    def models(self, limit: int, cursor: str | None) -> Page[ModelRecord]:
        items, next_cursor = self.page(
            MODELS_PATH, "SELECT * FROM core.model WHERE tenant_id = :tenant", ModelRecord, limit, cursor,
        )
        return Page(items=items, next_cursor=next_cursor)

    def create_model(self, body: ModelCreate, key: str) -> ModelRecord:
        def create() -> ModelRecord:
            row = self.execute("""
                INSERT INTO core.model (tenant_id, name, description)
                VALUES (:tenant, :name, :description) RETURNING *
            """, name=body.name, description=body.description).mappings().one()
            result = ModelRecord.model_validate(dict(row))
            self.audit("MODEL", result.id, "CREATE_MODEL", after=result)
            return result
        return self.post(MODELS_PATH, key, body, ModelRecord, create)

    def patch_model(self, model_id: UUID, body: ModelPatch, expected: int) -> ModelRecord:
        with self.session.begin():
            before = self.model(model_id, lock=True)
            self._version(before.version, expected)
            fields = before.model_copy(update=body.model_dump(exclude_unset=True))
            row = self.execute("""
                UPDATE core.model SET name = :name, description = :description, status = CAST(:status AS core.record_status),
                    version = version + 1, updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND id = :model RETURNING *
            """, model=model_id, name=fields.name, description=fields.description, status=fields.status).mappings().one()
            result = ModelRecord.model_validate(dict(row))
            self.audit("MODEL", model_id, "UPDATE_MODEL", before=before, after=result)
            return result

    def versions(self, model_id: UUID, limit: int, cursor: str | None) -> Page[VersionRecord]:
        self.model(model_id)
        items, next_cursor = self.page(
            f"{MODELS_PATH}/{model_id}/versions",
            "SELECT * FROM core.model_version WHERE tenant_id = :tenant AND model_id = :model",
            VersionRecord, limit, cursor, model=model_id,
        )
        return Page(items=items, next_cursor=next_cursor)

    def detail(self, model_id: UUID, version_id: UUID) -> VersionDetail:
        row = self.execute("""
            SELECT v.*, COALESCE(a.allocations, '[]'::jsonb) AS allocations
            FROM core.model_version AS v
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('asset_type', asset_type, 'security_id', security_id,
                    'target_weight', target_weight::text, 'tolerance', tolerance::text)
                    ORDER BY security_id NULLS FIRST) AS allocations
                FROM core.model_allocation WHERE tenant_id = :tenant AND model_version_id = v.id
            ) AS a ON TRUE
            WHERE v.tenant_id = :tenant AND v.model_id = :model AND v.id = :version
        """, model=model_id, version=version_id).mappings().one_or_none()
        if row is None:
            raise Problem(404, "MODEL_VERSION_NOT_FOUND", "Model version not found.")
        return VersionDetail.model_validate(dict(row))

    def _replace_allocations(self, version_id: UUID, body: Draft) -> None:
        ids = [item.security_id for item in body.allocations if item.security_id is not None]
        found = self.execute("""
            SELECT id FROM core.security WHERE tenant_id = :tenant AND id = ANY(CAST(:ids AS uuid[]))
        """, ids=ids).scalars().all()
        if len(found) != len(ids):
            raise Problem(404, "SECURITY_NOT_FOUND", "An allocation security was not found.")
        self.execute("""
            DELETE FROM core.model_allocation WHERE tenant_id = :tenant AND model_version_id = :version
        """, version=version_id)
        self.execute("""
            INSERT INTO core.model_allocation (tenant_id, model_version_id, asset_type, security_id, target_weight, tolerance)
            SELECT :tenant, :version, CAST(asset_type AS core.allocation_asset_type), security_id, target_weight, tolerance
            FROM jsonb_to_recordset(CAST(:allocations AS jsonb))
              AS a(asset_type text, security_id uuid, target_weight numeric, tolerance numeric)
        """, version=version_id, allocations=json.dumps(body.model_dump(mode="json")["allocations"]))

    def _active_model(self, model_id: UUID) -> None:
        if self.model(model_id, lock=True).status != "ACTIVE":
            raise Problem(409, "MODEL_ARCHIVED", "The model is archived.")

    def create_version(self, model_id: UUID, body: Draft, key: str) -> VersionDetail:
        def create() -> VersionDetail:
            self._active_model(model_id)
            version_id = self.execute("""
                INSERT INTO core.model_version (tenant_id, model_id, version_number)
                SELECT :tenant, :model, COALESCE(max(version_number), 0) + 1
                FROM core.model_version WHERE tenant_id = :tenant AND model_id = :model
                RETURNING id
            """, model=model_id).scalar_one()
            self._replace_allocations(version_id, body)
            result = self.detail(model_id, version_id)
            self.audit("MODEL_VERSION", version_id, "CREATE_MODEL_VERSION", after=result)
            return result
        return self.post(f"{MODELS_PATH}/{model_id}/versions", key, body, VersionDetail, create)

    def _draft(self, model_id: UUID, version_id: UUID) -> VersionDetail:
        self._active_model(model_id)
        before = self.detail(model_id, version_id)
        if before.state != "DRAFT":
            raise Problem(409, "MODEL_VERSION_PUBLISHED", "Published allocations cannot be changed.")
        return before

    def patch_version(self, model_id: UUID, version_id: UUID, body: Draft, expected: int) -> VersionDetail:
        with self.session.begin():
            before = self._draft(model_id, version_id)
            self._version(before.version, expected)
            self._replace_allocations(version_id, body)
            self.execute("""
                UPDATE core.model_version SET version = version + 1, updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND id = :version
            """, version=version_id)
            result = self.detail(model_id, version_id)
            self.audit("MODEL_VERSION", version_id, "UPDATE_MODEL_VERSION", before=before, after=result)
            return result

    def publish(self, model_id: UUID, version_id: UUID, body: Publish, key: str) -> VersionDetail:
        def create() -> VersionDetail:
            before = self._draft(model_id, version_id)
            if not any(item.asset_type == "CASH" for item in before.allocations) or sum(
                (item.target_weight for item in before.allocations), Decimal(0)
            ) != 1:
                raise Problem(422, "INVALID_ALLOCATIONS", "Include an explicit cash target and weights totaling 1.")
            self.execute("""
                UPDATE core.model_version SET state = 'PUBLISHED', version = version + 1,
                    published_at = statement_timestamp(), updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND id = :version
            """, version=version_id)
            result = self.detail(model_id, version_id)
            self.audit("MODEL_VERSION", version_id, "PUBLISH_MODEL_VERSION", before=before, after=result)
            return result
        return self.post(
            f"{MODELS_PATH}/{model_id}/versions/{version_id}/publish", key, body, VersionDetail, create, status=200,
        )

    def assign(self, account_id: UUID, sleeve_id: UUID, body: AssignmentCreate, key: str) -> Assignment:
        def create() -> Assignment:
            self._sleeve(account_id, sleeve_id, write=True)
            model_id = self.execute("""
                SELECT model_id FROM core.model_version
                WHERE tenant_id = :tenant AND id = :version AND state = 'PUBLISHED'
            """, version=body.model_version_id).scalar_one_or_none()
            if model_id is None:
                raise Problem(404, "PUBLISHED_MODEL_VERSION_NOT_FOUND", "Published model version not found.")
            self._active_model(model_id)
            at = self.execute("SELECT statement_timestamp()").scalar_one()
            previous = self.execute("""
                UPDATE core.model_assignment SET superseded_at = :at
                WHERE tenant_id = :tenant AND account_id = :account AND sleeve_id = :sleeve AND superseded_at IS NULL
                RETURNING *
            """, account=account_id, sleeve=sleeve_id, at=at).mappings().one_or_none()
            row = self.execute("""
                INSERT INTO core.model_assignment (tenant_id, account_id, sleeve_id, model_version_id,
                    minimum_cash_amount, minimum_cash_weight, assigned_at, created_at)
                VALUES (:tenant, :account, :sleeve, :version, :amount, :weight, :at, :at) RETURNING *
            """, account=account_id, sleeve=sleeve_id, version=body.model_version_id, at=at,
                amount=body.minimum_cash_amount, weight=body.minimum_cash_weight).mappings().one()
            result = self.assignment(account_id, sleeve_id, row["id"])
            self.audit(
                "MODEL_ASSIGNMENT", result.id, "ASSIGN_MODEL", account_id=account_id, after=result,
                before=Assignment.model_validate({**previous, "superseded_at": None}) if previous else None,
            )
            return result
        path = ASSIGNMENTS_PATH.format(account_id=account_id, sleeve_id=sleeve_id)
        return self.post(path, key, body, Assignment, create)

    def assignments(self, account_id: UUID, sleeve_id: UUID, limit: int, cursor: str | None) -> Page[Assignment]:
        self._sleeve(account_id, sleeve_id)
        items, next_cursor = self.page(
            ASSIGNMENTS_PATH.format(account_id=account_id, sleeve_id=sleeve_id),
            f"SELECT * FROM ({_ASSIGNMENT_DETAILS}) AS assignments WHERE TRUE",
            Assignment, limit, cursor, account=account_id, sleeve=sleeve_id,
        )
        return Page(items=items, next_cursor=next_cursor)

    def assignment(self, account_id: UUID, sleeve_id: UUID, assignment_id: UUID) -> Assignment:
        row = self.execute(
            _ASSIGNMENT_DETAILS + " AND a.id = :id", account=account_id, sleeve=sleeve_id, id=assignment_id,
        ).mappings().one_or_none()
        if row is None:
            raise Problem(404, "ASSIGNMENT_NOT_FOUND", "Model assignment not found.")
        return Assignment.model_validate(dict(row))

    def _check_restriction_security(self, body: RestrictionCreate) -> None:
        if body.type == "SECURITY" and self.execute("""
            SELECT id FROM core.security WHERE tenant_id = :tenant AND id = :security
        """, security=UUID(body.value)).scalar_one_or_none() is None:
            raise Problem(404, "SECURITY_NOT_FOUND", "Restriction security not found.")

    def create_restriction(self, account_id: UUID, body: RestrictionCreate, key: str) -> Restriction:
        def create() -> Restriction:
            self._account(account_id, write=True)
            self._check_restriction_security(body)
            row = self.execute("""
                INSERT INTO core.restriction (tenant_id, account_id, type, value, reason)
                VALUES (:tenant, :account, CAST(:type AS core.restriction_type), :value, :reason) RETURNING *
            """, account=account_id, type=body.type, value=body.value, reason=body.reason).mappings().one()
            result = Restriction.model_validate(dict(row))
            self.audit("RESTRICTION", result.id, "CREATE_RESTRICTION", after=result, account_id=account_id)
            return result
        return self.post(RESTRICTIONS_PATH.format(account_id=account_id), key, body, Restriction, create)

    def restriction(self, account_id: UUID, restriction_id: UUID) -> Restriction:
        row = self.execute("""
            SELECT * FROM core.restriction WHERE tenant_id = :tenant AND account_id = :account AND id = :id
        """, account=account_id, id=restriction_id).mappings().one_or_none()
        if row is None:
            raise Problem(404, "RESTRICTION_NOT_FOUND", "Restriction not found.")
        return Restriction.model_validate(dict(row))

    def restrictions(self, account_id: UUID, limit: int, cursor: str | None) -> Page[Restriction]:
        self._account(account_id)
        items, next_cursor = self.page(
            RESTRICTIONS_PATH.format(account_id=account_id),
            "SELECT * FROM core.restriction WHERE tenant_id = :tenant AND account_id = :account",
            Restriction, limit, cursor, account=account_id,
        )
        return Page(items=items, next_cursor=next_cursor)

    def patch_restriction(
        self, account_id: UUID, restriction_id: UUID, body: RestrictionPatch, expected: int,
    ) -> Restriction:
        with self.session.begin():
            self._account(account_id, write=True)
            before = self.restriction(account_id, restriction_id)
            self._version(before.version, expected)
            updates = body.model_dump(exclude_unset=True)
            status = updates.pop("status", before.status)
            try:
                fields = RestrictionCreate.model_validate({
                    **before.model_dump(include={"type", "value", "reason"}), **updates,
                })
            except ValidationError as exc:
                raise Problem(422, "INVALID_RESTRICTION", "Provide a valid restriction type and value.") from exc
            if status == "ACTIVE":
                self._check_restriction_security(fields)
            row = self.execute("""
                UPDATE core.restriction SET type = CAST(:type AS core.restriction_type),
                    value = :value, reason = :reason, status = CAST(:status AS core.restriction_status),
                    version = version + 1, updated_at = statement_timestamp()
                WHERE tenant_id = :tenant AND account_id = :account AND id = :id RETURNING *
            """, account=account_id, id=restriction_id, type=fields.type, value=fields.value,
                reason=fields.reason, status=status).mappings().one()
            result = Restriction.model_validate(dict(row))
            self.audit("RESTRICTION", restriction_id, "UPDATE_RESTRICTION", before=before, after=result, account_id=account_id)
            return result
