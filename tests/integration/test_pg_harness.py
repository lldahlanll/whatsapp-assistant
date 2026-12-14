"""Setiap test database mendapat database PostgreSQL sendiri."""

import asyncio

import pytest

from tests.pg import create_database, drop_database, run_sql


def test_each_test_gets_its_own_database(empty_pg_url: str) -> None:
    asyncio.run(run_sql(empty_pg_url, "CREATE TABLE t (id int)"))
    other = asyncio.run(create_database())
    try:
        assert other != empty_pg_url
        assert asyncio.run(run_sql(other, "SELECT to_regclass('t')")) is None
    finally:
        asyncio.run(drop_database(other))


def test_missing_test_database_url_fails_with_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match=r"docker compose -f docker-compose\.test\.yml up -d --wait"):
        asyncio.run(create_database())
