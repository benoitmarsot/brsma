# Author: benoitmarsot

import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL, create_engine
from sqlalchemy.orm import sessionmaker


load_dotenv(Path(__file__).resolve().parents[1] / "db" / "db-config.properties", override=False)


def _required_setting(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Environment variable {name} must be set")
    return value


engine = create_engine(
    URL.create(
        "postgresql+psycopg",
        username=_required_setting("DB_SMA_USERNAME"),
        password=_required_setting("DB_SMA_PASSWORD"),
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "5432")),
        database=_required_setting("DB_SMA_NAME"),
    ),
    connect_args={"options": "-c timezone=UTC"},
    hide_parameters=True,
)
SessionLocal = sessionmaker(bind=engine)
