"""Skrip scripts/reconcile_finance.py harus konsisten dengan perilaku service yang sebenarnya."""

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "reconcile_finance.py"
OWNER = "628111@s.whatsapp.net"


def _load():
    spec = importlib.util.spec_from_file_location("reconcile_finance", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["reconcile_finance"] = module  # dibutuhkan @dataclass
    spec.loader.exec_module(module)
    return module


@pytest.fixture
async def populated(pg_url: str):
    engine, factory = create_engine_and_session_factory(pg_url)
    svc = FinanceService(SQLAlchemyFinanceRepository(factory))
    bca = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    cash = await svc.create_account(OWNER, "Kas", AccountType.CASH, Decimal("0"))
    await svc.add_income(OWNER, Decimal("50000"), "gaji", account_id=bca.id)
    exp = await svc.add_expense(OWNER, Decimal("20000"), "makan", account_id=bca.id)
    await svc.transfer(OWNER, Decimal("10000"), bca.id, cash.id)
    gone = await svc.add_expense(OWNER, Decimal("5000"), "salah", account_id=bca.id)
    await svc.delete_transaction(OWNER, gone.id)
    await svc.reverse_transaction(OWNER, exp.id)
    yield engine
    await engine.dispose()


async def test_consistent_database_has_no_problems(populated: AsyncEngine) -> None:
    module = _load()
    async with populated.connect() as conn:
        report = await module.reconcile(conn)
    assert not report.has_problems, [f.message for f in report.findings]
    assert any("2 rekening, 5 transaksi" in f.message for f in report.findings)


async def test_tampered_balance_is_detected(populated: AsyncEngine) -> None:
    module = _load()
    async with populated.begin() as conn:
        await conn.execute(text("UPDATE finance_accounts SET balance = 1 WHERE name = 'BCA'"))
    async with populated.connect() as conn:
        report = await module.reconcile(conn)
    assert report.has_problems
    assert any("tidak konsisten" in f.message for f in report.findings)


async def test_owner_filter_ignores_other_owners(populated: AsyncEngine) -> None:
    module = _load()
    async with populated.begin() as conn:
        await conn.execute(text("UPDATE finance_accounts SET balance = -1 WHERE name = 'BCA'"))
    async with populated.connect() as conn:
        assert not (await module.reconcile(conn, owner="628999@s.whatsapp.net")).has_problems
        assert (await module.reconcile(conn, owner=OWNER)).has_problems


async def test_reconcile_connection_cannot_write(pg_url: str) -> None:
    module = _load()
    async with module.read_only_connection(pg_url) as conn:
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await conn.execute(text("UPDATE finance_accounts SET balance = 0"))


def test_cli_exit_codes(pg_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    module = _load()
    monkeypatch.setenv("DATABASE_URL", pg_url)
    assert module.main([]) == 0
    assert "OK" in capsys.readouterr().out

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://bot:rahasia@127.0.0.1:1/x")
    assert module.main([]) == 2
    captured = capsys.readouterr()
    assert "Tidak bisa membaca database" in captured.err
    assert "rahasia" not in captured.err + captured.out
