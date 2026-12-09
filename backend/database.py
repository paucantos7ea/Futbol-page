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
    cursor.execute("PRAGMA busy_timeout=15000;")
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


# Columns added after the first release. create_all() never alters an existing table, so
# databases created by older versions get them through ALTER TABLE ... ADD COLUMN.
_ADDED_COLUMNS: dict[str, dict[str, str]] = {
    "players": {
        "jersey": "INTEGER",
        "nationality": "VARCHAR(60)",
        "birth_date": "DATE",
        "availability": "VARCHAR(20) NOT NULL DEFAULT 'available'",
        "status_note": "VARCHAR(255)",
        "in_squad": "BOOLEAN NOT NULL DEFAULT 1",
        "roster_synced_at": "DATETIME",
    },
}


def migrate_db(bind: Any = None) -> list[str]:
    """Add missing columns to tables created by older versions. Returns the columns added."""
    added: list[str] = []
    with (bind or engine).begin() as conn:
        for table, columns in _ADDED_COLUMNS.items():
            existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if not existing:
                continue  # table not created yet: create_all builds it with every column
            for column, ddl in columns.items():
                if column not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                    added.append(f"{table}.{column}")
    return added


def init_db() -> None:
    """Create all SQLite tables if they do not yet exist and add columns from newer versions."""
    import backend.models  # noqa: F401  # Ensure all ORM models register on Base.metadata

    Base.metadata.create_all(bind=engine)
    migrate_db()
