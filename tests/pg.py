"""Database PostgreSQL sekali pakai untuk test (lihat docker-compose.test.yml)."""

import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from whatsapp_platform.infrastructure.database.pg_backup import pg_command

_HINT = (
    "TEST_DATABASE_URL belum diisi. Test database membutuhkan PostgreSQL:\n"
    "  docker compose -f docker-compose.test.yml up -d --wait\n"
    "  export TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/postgres\n"
    '  export PG_CLIENT_PREFIX="docker exec -i whatsapp-test-db"'
)


def _admin_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        raise RuntimeError(_HINT)
    return url


async def run_sql(url: str, sql: str, params: dict[str, Any] | None = None, autocommit: bool = False) -> Any:
    """Jalankan satu perintah lewat koneksi baru; kembalikan nilai pertama jika ada."""
    options = {"isolation_level": "AUTOCOMMIT"} if autocommit else {}
    engine = create_async_engine(url, poolclass=NullPool, **options)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return result.scalar() if result.returns_rows else None
    finally:
        await engine.dispose()


async def create_database(template: str | None = None) -> str:
    """Buat database baru (opsional: salinan dari URL template) dan kembalikan URL-nya."""
    admin = _admin_url()
    name = f"t_{uuid.uuid4().hex}"
    suffix = f' TEMPLATE "{make_url(template).database}"' if template else ""
    await run_sql(admin, f'CREATE DATABASE "{name}"{suffix}', autocommit=True)
    return make_url(admin).set(database=name).render_as_string(hide_password=False)


async def drop_database(url: str) -> None:
    await run_sql(_admin_url(), f'DROP DATABASE IF EXISTS "{make_url(url).database}" WITH (FORCE)', autocommit=True)


def restore_dump(dump: Path, url: str) -> None:
    """Pulihkan arsip pg_dump ke database `url`."""
    args, env = pg_command("pg_restore", url)
    with dump.open("rb") as src:
        subprocess.run([*args, "--no-owner", "--exit-on-error"], stdin=src, env=env, check=True)  # noqa: S603
