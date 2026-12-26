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


async def _create_template() -> str:
    url = await create_database()
    engine, _ = create_engine_and_session_factory(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    return url


@pytest.fixture(scope="session")
def _pg_template() -> Iterator[str]:
    """Database berskema lengkap; disalin untuk tiap test karena jauh lebih cepat daripada create_all."""
    url = asyncio.run(_create_template())
    yield url
    asyncio.run(drop_database(url))


@pytest.fixture
def pg_url(_pg_template: str) -> Iterator[str]:
    """Database PostgreSQL dengan skema lengkap dan tanpa data, dihapus setelah test."""
    url = asyncio.run(create_database(template=_pg_template))
    yield url
    asyncio.run(drop_database(url))


@pytest_asyncio.fixture
async def async_db_session_factory(pg_url: str):
    engine, session_factory = create_engine_and_session_factory(pg_url)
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


@pytest.fixture(autouse=True)
def _no_typing_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """Jeda "mengetik" balasan AI dimatikan agar test tidak menunggu; test jeda mengisinya sendiri."""
    monkeypatch.setenv("AI_TYPING_MIN_SECONDS", "0")
    monkeypatch.setenv("AI_TYPING_MAX_SECONDS", "0")
