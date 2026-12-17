"""Pemindah data SQLite -> PostgreSQL: semua baris pindah dengan nilai yang sama, atau tidak satu pun."""

from __future__ import annotations

import asyncio
import hashlib
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from tests.pg import run_sql
from whatsapp_platform.infrastructure.ai.ai_store import AIStore
from whatsapp_platform.infrastructure.ai.interfaces import ProviderMessage
from whatsapp_platform.infrastructure.database import import_sqlite as importer
from whatsapp_platform.infrastructure.database.base import Base
from whatsapp_platform.infrastructure.database.import_sqlite import (
    POSTGRES_ONLY_TABLES,
    SqliteImportError,
    import_sqlite,
)
from whatsapp_platform.infrastructure.database.models import FinanceTransactionModel
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository

OWNER = "628111000001@s.whatsapp.net"
SESSION_SCHEMA = Path(__file__).parents[1] / "fixtures" / "sqlite_session_schema.sql"
AI_SCHEMA = """
CREATE TABLE chat_config (chat_id TEXT PRIMARY KEY, ai_enabled BOOLEAN NOT NULL DEFAULT 0, model TEXT NULL,
  notice_sent BOOLEAN NOT NULL DEFAULT 0, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE chat_context (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, role TEXT NOT NULL,
  content TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE user_memory (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, user_id TEXT NOT NULL,
  content TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
ALTER TABLE chat_config ADD COLUMN context_reset_at TEXT NULL;
CREATE TABLE chat_summary (chat_id TEXT PRIMARY KEY, summary TEXT);
"""
T = "2026-12-01 03:04:05.678901"

EXPECTED = {
    "whatsapp_sessions": 1,
    "whatsapp_messages": 2,
    "whatsapp_contacts": 1,
    "whatsapp_conversations": 1,
    "finance_accounts": 2,
    "finance_categories": 1,
    "finance_transactions": 4,
    "finance_budgets": 1,
    "finance_audit_log": 1,
    "scheduled_tasks": 1,
    "ai_chat_config": 1,
    "ai_chat_context": 2,
    "ai_user_memory": 1,
}


def _insert(conn: sqlite3.Connection, table: str, **values: object) -> None:
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(values.values()))  # noqa: S608


def _tx(conn: sqlite3.Connection, tx_id: str, amount: object, **extra: object) -> None:
    values: dict[str, object] = {
        "id": tx_id, "owner_jid": OWNER, "account_id": "acc1", "transaction_type": "expense", "amount": amount,
        "transaction_date": T, "created_at": T, "is_reversed": 0,
    }
    _insert(conn, "finance_transactions", **(values | extra))


@pytest.fixture
def sources(tmp_path: Path) -> tuple[Path, Path]:
    session_db, ai_db = tmp_path / "session.db", tmp_path / "ai_data.db"
    with sqlite3.connect(session_db) as c:
        c.executescript(SESSION_SCHEMA.read_text())
        _insert(c, "whatsapp_sessions", id="default", status="CONNECTED", created_at=T, reconnect_attempts=0)
        for i, text in (("m1", "halo \U0001f600"), ("m2", "ada\x00nul")):
            _insert(c, "whatsapp_messages", id=i, chat_jid="c", sender_jid="s", text_content=text, media_type="TEXT",
                    direction="INBOUND", status="DELIVERED", timestamp=T, push_name="Budi", is_from_me=0)
        _insert(c, "whatsapp_contacts", jid="k", name=None, push_name="Budi", is_business=1)
        _insert(c, "whatsapp_conversations", jid="c", last_message_at=None, unread_count=3, is_group=1, created_at=T)
        _insert(c, "finance_accounts", id="acc1", owner_jid=OWNER, name="BCA", balance=0.7999999999999999,
                is_active=1, created_at=T)
        _insert(c, "finance_accounts", id="acc2", owner_jid=OWNER, name="Tunai", balance=9999999999999,
                is_active=0, created_at=T)
        _insert(c, "finance_categories", id="cat1", owner_jid=OWNER, name="Makan", category_type="expense",
                icon="\U0001f35c", is_default=1, created_at=T)
        _tx(c, "t1", 25000.5, transaction_date="2026-11-30 17:30:00", category_id="cat1", idempotency_key="k1")
        _tx(c, "t2", 10, is_reversed=1, deleted_at="2026-12-02 00:00:00.000000")
        _tx(c, "t3", 20, is_reversed=1)
        _tx(c, "t4", 20, transaction_type="income", reversal_of_id="t3", is_reversed=1)
        _insert(c, "finance_budgets", id="b1", owner_jid=OWNER, category_id="cat1", amount=1000000, month=12,
                year=2026, created_at=T, updated_at=T, is_recurring=0)
        _insert(c, "finance_audit_log", id="a1", owner_jid=OWNER, entity_type="transaction", entity_id="t2",
                action="delete", summary="Hapus", snapshot='{"amount": "10"}', created_at=T)
        _insert(c, "scheduled_tasks", id="s1", owner_jid=OWNER, chat_jid=OWNER, short_id=1, kind="reminder",
                message="bayar", recurrence="daily", next_run_at=T, is_active=1, run_count=0, fail_count=0,
                created_at=T)
    with sqlite3.connect(ai_db) as c:
        c.executescript(AI_SCHEMA)
        _insert(c, "chat_config", chat_id="c", ai_enabled=1, context_reset_at="2026-12-01T10:00:00+07:00")
        _insert(c, "chat_context", id=5, chat_id="c", role="user", content="halo")
        _insert(c, "chat_context", id=9, chat_id="c", role="assistant", content="hai")
        _insert(c, "user_memory", id=3, chat_id="c", user_id="u", content="suka kopi")
        _insert(c, "chat_summary", chat_id="c", summary="sisa lama")
    return session_db, ai_db


async def _target_counts(url: str) -> dict[str, int]:
    return {t: await run_sql(url, f'SELECT count(*) FROM "{t}"') for t in EXPECTED}  # noqa: S608


async def _assert_empty(url: str) -> None:
    assert set((await _target_counts(url)).values()) == {0}


def test_every_application_table_is_imported() -> None:
    assert set(EXPECTED) == set(Base.metadata.tables) - POSTGRES_ONLY_TABLES


def test_app_login_tables_are_never_imported() -> None:
    assert {"finance_api_authenticator", "finance_api_pairings"} <= POSTGRES_ONLY_TABLES


async def test_imports_every_row(sources, pg_url, async_db_session_factory, capsys) -> None:
    assert await import_sqlite(*sources, pg_url) == EXPECTED
    assert await _target_counts(pg_url) == EXPECTED
    assert "chat_summary" in capsys.readouterr().out  # tabel yang tidak dipindah harus disebut

    repo = SQLAlchemyFinanceRepository(async_db_session_factory)
    december = await repo.get_monthly_summary(OWNER, 2026, 12)
    assert december.total_expense == Decimal("25000.50")  # 30 Nov 17:30 UTC = 1 Des WIB
    assert await run_sql(pg_url, "SELECT balance FROM finance_accounts WHERE id='acc1'") == Decimal("0.80")
    assert await run_sql(pg_url, "SELECT balance FROM finance_accounts WHERE id='acc2'") == Decimal("9999999999999.00")
    assert await run_sql(pg_url, "SELECT created_at FROM finance_accounts WHERE id='acc1'") == datetime(
        2026, 12, 1, 3, 4, 5, 678901, tzinfo=UTC
    )
    assert await run_sql(pg_url, "SELECT text_content FROM whatsapp_messages WHERE id='m1'") == "halo \U0001f600"
    assert await run_sql(pg_url, "SELECT text_content FROM whatsapp_messages WHERE id='m2'") == "adanul"
    async with async_db_session_factory() as session:
        deleted = await session.get(FinanceTransactionModel, "t2")
        assert deleted.is_reversed is True
        assert deleted.deleted_at == datetime(2026, 12, 2, tzinfo=UTC)
    config = (await AIStore(async_db_session_factory).load_all_configs())["c"]
    assert config.enabled is True
    assert config.context_reset_at == datetime(2026, 12, 1, 3, 0, tzinfo=UTC)


async def test_source_files_are_unchanged(sources, pg_url) -> None:
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in sources]
    await import_sqlite(*sources, pg_url)
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in sources] == before


async def test_includes_rows_still_in_the_wal_file(sources, pg_url) -> None:
    """Setelah bot berhenti, data terbaru bisa masih ada di session.db-wal."""
    writer = sqlite3.connect(sources[0])
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        _tx(writer, "t5", 7)
        writer.commit()
        assert (await import_sqlite(*sources, pg_url))["finance_transactions"] == 5
    finally:
        writer.close()


async def test_new_context_after_import_gets_next_id(sources, pg_url, async_db_session_factory) -> None:
    await import_sqlite(*sources, pg_url)
    store = AIStore(async_db_session_factory)
    await store.append_context_message("c", ProviderMessage(role="user", content="baru"))
    await store.replace_memories("lain", "u", ["baru"])
    assert await run_sql(pg_url, "SELECT max(id) FROM ai_chat_context") == 10
    assert await run_sql(pg_url, "SELECT max(id) FROM ai_user_memory") == 4


async def test_refuses_non_empty_target(sources, pg_url) -> None:
    await import_sqlite(*sources, pg_url)
    with pytest.raises(SqliteImportError, match="sudah berisi"):
        await import_sqlite(*sources, pg_url)
    assert await _target_counts(pg_url) == EXPECTED


async def test_refuses_target_without_schema(sources, empty_pg_url) -> None:
    with pytest.raises(SqliteImportError, match="alembic upgrade head"):
        await import_sqlite(*sources, empty_pg_url)


async def test_refuses_unknown_source_revision(sources, pg_url) -> None:
    with sqlite3.connect(sources[0]) as c:
        c.execute("UPDATE alembic_version SET version_num = 'h1a2b3c4d5e6'")
    with pytest.raises(SqliteImportError, match="i1a2b3c4d5e6"):
        await import_sqlite(*sources, pg_url)
    await _assert_empty(pg_url)


async def test_refuses_missing_source_without_creating_it(sources, pg_url, tmp_path) -> None:
    missing = tmp_path / "tidak-ada.db"
    with pytest.raises(SqliteImportError, match=r"tidak-ada.db"):
        await import_sqlite(missing, sources[1], pg_url)
    assert not missing.exists()


async def test_dry_run_writes_nothing(sources, pg_url) -> None:
    assert await import_sqlite(*sources, pg_url, dry_run=True) == EXPECTED
    await _assert_empty(pg_url)
    assert await import_sqlite(*sources, pg_url) == EXPECTED


@pytest.mark.parametrize(
    ("column", "value"),
    [("status", "X" * 25), ("push_name", "P" * 101), ("timestamp", "kemarin"), ("is_from_me", 7)],
)
async def test_failure_rolls_back_without_leaking_content(sources, pg_url, column, value) -> None:
    with sqlite3.connect(sources[0]) as c:
        c.execute(f"UPDATE whatsapp_messages SET text_content = 'RAHASIA', {column} = ? WHERE id = 'm2'", (value,))  # noqa: S608
    with pytest.raises(SqliteImportError) as caught:
        await import_sqlite(*sources, pg_url)
    message = str(caught.value)
    assert "whatsapp_messages" in message
    assert "m2" in message
    assert column in message
    assert "RAHASIA" not in message
    assert str(value) not in message or len(str(value)) == 1
    await _assert_empty(pg_url)


async def test_database_error_does_not_leak_content(sources, pg_url) -> None:
    await run_sql(pg_url, "ALTER TABLE whatsapp_messages ADD CONSTRAINT uji CHECK (text_content <> 'RAHASIA')")
    with sqlite3.connect(sources[0]) as c:
        c.execute("UPDATE whatsapp_messages SET text_content = 'RAHASIA' WHERE id = 'm2'")
    with pytest.raises(SqliteImportError, match="whatsapp_messages") as caught:
        await import_sqlite(*sources, pg_url)
    assert "RAHASIA" not in str(caught.value)
    assert caught.value.__suppress_context__  # traceback tidak mencetak galat asli beserta isinya
    await _assert_empty(pg_url)


async def test_refuses_amount_with_more_than_two_decimals(sources, pg_url) -> None:
    with sqlite3.connect(sources[0]) as c:
        c.execute("UPDATE finance_transactions SET amount = 10.126 WHERE id = 't2'")
    with pytest.raises(SqliteImportError, match=r"finance_transactions.*t2.*amount"):
        await import_sqlite(*sources, pg_url)
    await _assert_empty(pg_url)


async def test_mismatch_rolls_back(sources, pg_url, monkeypatch) -> None:
    original = importer._read_target

    async def altered(conn, table):
        rows = await original(conn, table)
        if table.name == "finance_accounts":
            rows[("acc1",)]["balance"] += Decimal("0.01")
        return rows

    monkeypatch.setattr(importer, "_read_target", altered)
    with pytest.raises(SqliteImportError, match=r"finance_accounts.*acc1.*balance"):
        await import_sqlite(*sources, pg_url)
    await _assert_empty(pg_url)


async def test_cli_reports_failure_without_traceback(sources, monkeypatch, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:sandi-rahasia@127.0.0.1:1/x")
    args = ["--session-db", str(sources[0]), "--ai-db", str(sources[1])]
    assert await asyncio.to_thread(importer.main, args) == 1
    err = capsys.readouterr().err
    assert "gagal" in err.lower()
    assert "sandi-rahasia" not in err


async def test_cli_dry_run(sources, pg_url, monkeypatch, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", pg_url)
    args = ["--session-db", str(sources[0]), "--ai-db", str(sources[1]), "--dry-run"]
    assert await asyncio.to_thread(importer.main, args) == 0
    out = capsys.readouterr().out
    assert "finance_transactions" in out
    assert "tidak ada yang ditulis" in out
    await _assert_empty(pg_url)
