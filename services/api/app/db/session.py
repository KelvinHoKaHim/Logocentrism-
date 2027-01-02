"""Async SQLAlchemy engine/session helpers and raw PostgreSQL migration runner."""

from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import Any

import asyncpg
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
_METADATA_COLUMNS_READY = False
_LISTENING_PROGRESS_READY = False


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_db_engine(database_url: str | None = None) -> AsyncEngine:
    """Create an AsyncEngine with SQLite foreign-key enforcement when applicable."""
    url = database_url or get_settings().database_url
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if url.startswith("postgresql"):
        kwargs.update(
            {
                "pool_size": 10,
                "max_overflow": 20,
                "pool_recycle": 280,
                "pool_timeout": 15,
            }
        )
    if url.startswith("postgresql") and ("pooler.supabase.com" in url or ":6543" in url):
        kwargs["connect_args"] = {"statement_cache_size": 0}
    engine = create_async_engine(url, **kwargs)
    if url.startswith("sqlite"):
        event.listen(engine.sync_engine, "connect", _enable_sqlite_foreign_keys)
    return engine


@lru_cache
def get_engine() -> AsyncEngine:
    """Return cached AsyncEngine configured from application settings."""
    return create_db_engine()


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return an async session factory bound to the shared engine."""
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def ensure_book_metadata_columns(session: AsyncSession) -> None:
    """Add description columns on existing databases that predate migration 005."""
    global _METADATA_COLUMNS_READY
    if _METADATA_COLUMNS_READY:
        return
    bind = session.get_bind()
    dialect = bind.dialect.name if bind is not None else ""
    if dialect == "sqlite":
        rows = (await session.execute(text("PRAGMA table_info(books)"))).all()
        columns = {str(row[1]) for row in rows}
        if "description" not in columns:
            await session.execute(text("ALTER TABLE books ADD COLUMN description TEXT"))
        if "description_source" not in columns:
            await session.execute(text("ALTER TABLE books ADD COLUMN description_source TEXT"))
        _METADATA_COLUMNS_READY = True
        return
    await session.execute(text("ALTER TABLE books ADD COLUMN IF NOT EXISTS description TEXT NULL"))
    await session.execute(
        text("ALTER TABLE books ADD COLUMN IF NOT EXISTS description_source TEXT NULL")
    )
    _METADATA_COLUMNS_READY = True


async def ensure_listening_progress_table(session: AsyncSession) -> None:
    """Create listening_progress on existing databases that predate migration 006."""
    global _LISTENING_PROGRESS_READY
    if _LISTENING_PROGRESS_READY:
        return
    bind = session.get_bind()
    dialect = bind.dialect.name if bind is not None else ""
    if dialect == "sqlite":
        await session.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS listening_progress (
                    id CHAR(32) NOT NULL PRIMARY KEY,
                    user_id CHAR(32) NOT NULL,
                    book_id CHAR(32) NOT NULL,
                    chapter_id CHAR(32) NOT NULL,
                    chapter_index INTEGER NOT NULL,
                    position_ms INTEGER NOT NULL DEFAULT 0,
                    furthest_ms INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    completed BOOLEAN NOT NULL DEFAULT 0,
                    updated_at DATETIME NOT NULL,
                    FOREIGN KEY(book_id) REFERENCES books (id) ON DELETE CASCADE,
                    FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE CASCADE,
                    UNIQUE (user_id, chapter_id)
                )
                """
            )
        )
        await session.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_listening_progress_user_updated "
                "ON listening_progress (user_id, updated_at)"
            )
        )
        await session.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_listening_progress_user_book "
                "ON listening_progress (user_id, book_id)"
            )
        )
        _LISTENING_PROGRESS_READY = True
        return
    await session.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS listening_progress (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id UUID NOT NULL,
                book_id UUID NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                chapter_id UUID NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
                chapter_index INTEGER NOT NULL CHECK (chapter_index >= 0),
                position_ms INTEGER NOT NULL DEFAULT 0 CHECK (position_ms >= 0),
                furthest_ms INTEGER NOT NULL DEFAULT 0 CHECK (furthest_ms >= 0),
                duration_ms INTEGER NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
                completed BOOLEAN NOT NULL DEFAULT FALSE,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT uq_listening_progress_user_chapter UNIQUE (user_id, chapter_id)
            )
            """
        )
    )
    await session.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_listening_progress_user_updated "
            "ON listening_progress (user_id, updated_at DESC)"
        )
    )
    await session.execute(
        text(
            "CREATE INDEX IF NOT EXISTS idx_listening_progress_user_book "
            "ON listening_progress (user_id, book_id)"
        )
    )
    _LISTENING_PROGRESS_READY = True


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an AsyncSession."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session


def _normalize_asyncpg_dsn(database_url: str) -> str:
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+asyncpg://")
    return database_url


async def run_postgres_migrations(
    database_url: str,
    migrations_dir: Path | None = None,
) -> list[str]:
    """Execute sorted raw SQL migration files via asyncpg simple query protocol."""
    target_dir = migrations_dir or DEFAULT_MIGRATIONS_DIR
    sql_files = sorted(target_dir.glob("*.sql"))
    conn = await asyncpg.connect(_normalize_asyncpg_dsn(database_url))
    applied: list[str] = []
    try:
        for sql_file in sql_files:
            sql_text = sql_file.read_text(encoding="utf-8")
            # Execute without bind parameters so asyncpg uses the simple query
            # protocol, allowing multi-statement scripts and DO $$ blocks.
            await conn.execute(sql_text)
            applied.append(sql_file.name)
    finally:
        await conn.close()
    return applied
