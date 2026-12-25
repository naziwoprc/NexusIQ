"""Database engines and sessions (SQLAlchemy 2.x + psycopg 3)."""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

_CONNECT_ARGS = {"options": "-c timezone=UTC"}

engine = create_engine(
    settings.database_url, pool_pre_ping=True, pool_size=5, max_overflow=5,
    connect_args=_CONNECT_ARGS,
)
readonly_engine = create_engine(
    settings.readonly_database_url, pool_pre_ping=True, pool_size=5, max_overflow=5,
    connect_args=_CONNECT_ARGS,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
ReadOnlySession = sessionmaker(bind=readonly_engine, autoflush=True, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
