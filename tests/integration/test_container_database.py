"""Urutan startup database di container: tolak URL salah, backup, migrasi."""

from pathlib import Path

import pytest

import whatsapp_platform.container as container_module
from tests.pg import run_sql
from whatsapp_platform.container import Container
from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.database.base import DatabaseConfigError


@pytest.mark.parametrize("url", ["", "sqlite+aiosqlite:///./storage/session.db"])
async def test_container_refuses_to_start_without_postgres(url: str) -> None:
    with pytest.raises(DatabaseConfigError, match="DATABASE_URL"):
        await Container(Settings(database_url=url)).initialize()


async def test_startup_migrates_empty_database(
    empty_pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", empty_pg_url)
    monkeypatch.setattr(container_module, "BACKUP_ROOT", tmp_path)
    await Container(Settings(database_url=empty_pg_url))._run_migrations()
    assert await run_sql(empty_pg_url, "SELECT to_regclass('finance_accounts') IS NOT NULL") is True
    assert list(tmp_path.iterdir()) == []


async def test_startup_stops_when_backup_fails(
    seeded_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", seeded_url)
    monkeypatch.setattr(container_module, "BACKUP_ROOT", tmp_path)
    monkeypatch.setenv("PG_CLIENT_PREFIX", "/tidak/ada/perintah")
    with pytest.raises(RuntimeError, match="Database backup before migration failed"):
        await Container(Settings(database_url=seeded_url))._run_migrations()
    assert await run_sql(seeded_url, "SELECT to_regclass('finance_accounts')") is None
