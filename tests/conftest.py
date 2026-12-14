"""Shared Pytest fixtures."""

import asyncio
from collections.abc import Iterator

import pytest
import pytest_asyncio

from tests.pg import create_database, drop_database, run_sql
from whatsapp_platform.infrastructure.database.base import (
    Base,
    create_engine_and_session_factory,
)


@pytest_asyncio.fixture
async def async_db_session_factory():
    engine, session_factory = create_engine_and_session_factory(
        "sqlite+aiosqlite:///:memory:"
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield session_factory
    await engine.dispose()


@pytest.fixture
def empty_pg_url() -> Iterator[str]:
    """Database PostgreSQL kosong, dihapus setelah test."""
    url = asyncio.run(create_database())
    yield url
    asyncio.run(drop_database(url))


@pytest.fixture
def seeded_url() -> Iterator[str]:
    """Database berisi tabel kecil t(id, v) untuk test backup."""
    url = asyncio.run(create_database())
    asyncio.run(run_sql(url, "CREATE TABLE t AS SELECT * FROM (VALUES (1, 'satu'), (2, 'dua')) AS x(id, v)"))
    yield url
    asyncio.run(drop_database(url))
