# Author: benoitmarsot

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from api_errors import Problem
from auth import Principal
from portfolio_tools.registry import TOOLS


SkillKey = Annotated[str, StringConstraints(max_length=64, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")]
EQUITY_PRICE_SKILL_KEY = "ledger.lookup_equity_price"
Instruction = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class SkillDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    description: Instruction
    required_inputs: Annotated[list[Name], Field(max_length=12)]
    tools: Annotated[list[Name], Field(min_length=1, max_length=20)]
    instructions: Annotated[list[Instruction], Field(min_length=1, max_length=8)]

    @field_validator("tools")
    @classmethod
    def known_tools(cls, tools: list[str]) -> list[str]:
        if len(set(tools)) != len(tools) or not set(tools) <= TOOLS.keys():
            raise ValueError("Skill tools must be unique registered tool names.")
        return tools


class SkillRevision(BaseModel):
    key: SkillKey
    revision: int
    definition: SkillDefinition


class PinnedSkill(BaseModel):
    key: SkillKey
    revision: Annotated[int, Field(gt=0)]


class SkillService:
    def __init__(self, session: Session, principal: Principal) -> None:
        self.session = session
        self.principal = principal

    def published(self) -> list[SkillRevision]:
        rows = self.session.execute(text("""
            WITH tenant_skills AS (
                SELECT s.skill_key AS key, r.revision, r.definition
                FROM core.skill s JOIN core.skill_revision r
                  ON (r.tenant_id, r.skill_id, r.revision) = (s.tenant_id, s.id, s.current_revision)
                WHERE s.tenant_id = :tenant
            )
            (SELECT key, revision, definition FROM tenant_skills
             WHERE key <> :price_skill_key ORDER BY key LIMIT 25)
            UNION ALL
            SELECT key, revision, definition FROM tenant_skills WHERE key = :price_skill_key
            ORDER BY key
        """), {"tenant": self.principal.tenant_id, "price_skill_key": EQUITY_PRICE_SKILL_KEY}).mappings().all()
        return [
            SkillRevision(key=row["key"], revision=row["revision"], definition=self._validate(row["definition"]))
            for row in rows
        ]

    def pinned_tool(self, pinned: PinnedSkill, tool: str) -> None:
        definition = self.session.execute(text("""
            SELECT r.definition FROM core.skill s JOIN core.skill_revision r
              ON (r.tenant_id, r.skill_id) = (s.tenant_id, s.id)
            WHERE s.tenant_id = :tenant AND s.skill_key = :key AND r.revision = :revision
        """), {"tenant": self.principal.tenant_id, "key": pinned.key, "revision": pinned.revision}).scalar_one_or_none()
        if definition is None or tool not in self._validate(definition).tools:
            raise Problem(409, "SKILL_REVISION_UNAVAILABLE", "The pinned skill cannot execute this tool.")

    @staticmethod
    def _validate(definition: object) -> SkillDefinition:
        try:
            return SkillDefinition.model_validate(definition)
        except ValidationError:
            raise Problem(409, "INVALID_SKILL_DEFINITION", "A stored skill definition is invalid.") from None
