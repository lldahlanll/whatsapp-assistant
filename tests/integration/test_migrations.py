"""Pastikan migrasi Alembic aman dijalankan otomatis saat deploy."""

import asyncio
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

import whatsapp_platform.infrastructure.database.models  # noqa: F401
from alembic import command
from tests.pg import run_sql
from whatsapp_platform.infrastructure.database.base import Base, create_engine_and_session_factory

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HEAD = "r1a2b3c4d5e6"
HEAD = "r1a2b3c4d5e6"


@pytest.fixture
def db_url(empty_pg_url: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("DATABASE_URL", empty_pg_url)
    return empty_pg_url


def _alembic_config() -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    return config


def _table_count(url: str) -> int:
    return asyncio.run(
        run_sql(url, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'")
    )


def test_upgrade_is_committed(db_url: str) -> None:
    """Dibaca lewat koneksi baru: dulu Alembic melapor sukses padahal semuanya di-rollback."""
    command.upgrade(_alembic_config(), "head")
    assert asyncio.run(run_sql(db_url, "SELECT version_num FROM alembic_version")) == HEAD
    assert _table_count(db_url) == len(Base.metadata.tables)


def test_models_match_migrations(db_url: str) -> None:
    """Gagal jika model diubah tanpa membuat file migrasi baru."""
    command.upgrade(_alembic_config(), "head")

    async def diff() -> list:
        engine, _ = create_engine_and_session_factory(db_url)
        async with engine.connect() as conn:
            result = await conn.run_sync(
                lambda c: compare_metadata(
                    MigrationContext.configure(c, opts={"compare_type": True, "compare_server_default": True}),
                    Base.metadata,
                )
            )
        await engine.dispose()
        return result

    found = asyncio.run(diff())
    assert found == [], f"Model berubah tanpa migrasi Alembic: {found}"


def test_migrations_upgrade_downgrade_roundtrip(db_url: str) -> None:
    config = _alembic_config()
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    assert _table_count(db_url) == 0
    command.upgrade(config, "head")
    assert _table_count(db_url) == len(Base.metadata.tables)


def test_duplicate_category_is_rejected_by_database(db_url: str) -> None:
    command.upgrade(_alembic_config(), "head")
    insert = (
        "INSERT INTO finance_categories (id, owner_jid, name, category_type, is_default, created_at) "
        "VALUES (:id, 'o', 'Makanan', 'expense', false, now())"
    )
    asyncio.run(run_sql(db_url, insert, {"id": "a"}))
    with pytest.raises(IntegrityError):
        asyncio.run(run_sql(db_url, insert, {"id": "b"}))


def test_idempotency_key_is_unique_per_owner_but_optional(db_url: str) -> None:
    command.upgrade(_alembic_config(), "head")
    insert = (
        "INSERT INTO finance_transactions (id, owner_jid, account_id, transaction_type, amount, transaction_date, "
        "is_reversed, created_at, idempotency_key) VALUES (:id, 'o', 'acc', 'expense', 1, now(), false, now(), :key)"
    )
    for tx_id in ("a", "b"):
        asyncio.run(run_sql(db_url, insert, {"id": tx_id, "key": None}))
    asyncio.run(run_sql(db_url, insert, {"id": "c", "key": "wa:M1"}))
    with pytest.raises(IntegrityError):
        asyncio.run(run_sql(db_url, insert, {"id": "d", "key": "wa:M1"}))
