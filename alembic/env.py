"""Alembic async-compatible environment configuration.

Reads database URL from Settings (environment variables), not alembic.ini.
Supports SQLAlchemy 2.0 async engine (asyncpg).
"""

import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context

# ---------------------------------------------------------------------------
# Path setup: ensure src/ is importable
# ---------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "src"))

# ---------------------------------------------------------------------------
# Import project modules AFTER sys.path is set
# ---------------------------------------------------------------------------
# Import all models so Alembic can detect them for autogenerate
import whatsapp_platform.infrastructure.database.models  # noqa: E402, F401
from whatsapp_platform.infrastructure.config.settings import Settings  # noqa: E402
from whatsapp_platform.infrastructure.database.base import Base, ensure_postgres_url  # noqa: E402
from whatsapp_platform.infrastructure.database.types import SafeString, SafeText, UTCDateTime  # noqa: E402

# ---------------------------------------------------------------------------
# Alembic Config object
# ---------------------------------------------------------------------------
config = context.config

# Setup logging from alembic.ini
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Metadata for autogenerate support
target_metadata = Base.metadata


def get_database_url() -> str:
    """Load database URL from environment / Settings."""
    settings = Settings()
    return settings.database_url


def _render_item(kind: str, obj: Any, _autogen_context: Any) -> str | bool:
    """Tulis tipe kolom aplikasi sebagai tipe SQLAlchemy biasa, agar migrasi tidak bergantung pada kode aplikasi."""
    if kind == "type":
        if isinstance(obj, UTCDateTime):
            return "sa.DateTime(timezone=True)"
        if isinstance(obj, SafeString):
            return f"sa.String(length={obj.length})"
        if isinstance(obj, SafeText):
            return "sa.Text()"
    return False


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (no live DB connection needed).

    Useful for generating SQL scripts without a running database.
    """
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        render_item=_render_item,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, compare_type=True, render_item=_render_item
    )
    # Tanpa begin_transaction, PostgreSQL membatalkan semua DDL saat koneksi ditutup,
    # sementara Alembic tetap melaporkan migrasi berhasil.
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """Run migrations in 'online' mode (with live DB connection)."""
    url = get_database_url()
    ensure_postgres_url(url)
    connectable = create_async_engine(url, echo=False)

    async with connectable.connect() as connection:
        await connection.run_sync(_run_migrations)
        await connection.commit()

    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
