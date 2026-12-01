# Author: benoitmarsot

import hashlib
import os
from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Header
from itsdangerous import URLSafeSerializer, URLSafeTimedSerializer
from pydantic import StringConstraints
from sqlalchemy.orm import Session


def _session() -> Iterator[Session]:
    from database import SessionLocal

    with SessionLocal() as session:
        yield session


DatabaseSession = Annotated[Session, Depends(_session)]
_KEY_MAX_LENGTH = 200
_KEY_PATTERN = r"^[!-~]+$"
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", max_length=_KEY_MAX_LENGTH, pattern=_KEY_PATTERN)
]
IdempotencyKeyValue = Annotated[str, StringConstraints(max_length=_KEY_MAX_LENGTH, pattern=_KEY_PATTERN)]


def _signing_secret() -> str:
    secret = os.environ.get("ACCOUNT_CURSOR_SECRET", "")
    if len(secret.encode()) < 32:
        raise RuntimeError("ACCOUNT_CURSOR_SECRET must contain at least 32 bytes")
    return secret


@lru_cache(maxsize=3)
def cursor_serializer(salt: str) -> URLSafeSerializer:
    return URLSafeSerializer(_signing_secret(), salt=salt, signer_kwargs={"digest_method": hashlib.sha256})


@lru_cache(maxsize=1)
def sleeve_confirmation_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        _signing_secret(), salt="ai-sleeve-confirmation-v1", signer_kwargs={"digest_method": hashlib.sha256},
    )


@lru_cache(maxsize=1)
def portfolio_confirmation_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(
        _signing_secret(), salt="ai-portfolio-confirmation-v1", signer_kwargs={"digest_method": hashlib.sha256},
    )
