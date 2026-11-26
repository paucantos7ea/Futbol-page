"""SQLAlchemy 2.0 SQLite (WAL mode) engine, session factory, and Base."""

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import settings

DATABASE_URL = f"sqlite:///{settings.resolved_db_path}"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce SQLite WAL journal mode, foreign key integrity, and NORMAL sync."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    """Declarative base for all Football Quant ORM models."""


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and ensure it closes after request completion."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all SQLite tables if they do not yet exist."""
    import backend.models  # noqa: F401  # Ensure all ORM models register on Base.metadata

    Base.metadata.create_all(bind=engine)
