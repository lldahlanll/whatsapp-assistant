"""scripts/_reset_finance_helper.py: hanya pemilik yang diminta, dengan backup, dan semua-atau-tidak."""

import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.exc import DBAPIError

from tests.pg import restore_dump, run_sql
from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.database.pg_backup import BackupError
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "_reset_finance_helper.py"
OWNER, OTHER = "628111@s.whatsapp.net", "628222@s.whatsapp.net"


def _load():
    spec = importlib.util.spec_from_file_location("reset_finance_helper", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _rows(url: str, table: str, owner: str) -> int:
    return await run_sql(url, f"SELECT count(*) FROM {table} WHERE owner_jid = :o", {"o": owner})  # noqa: S608


@pytest.fixture
async def two_owners(pg_url: str, async_db_session_factory) -> str:
    svc = FinanceService(SQLAlchemyFinanceRepository(async_db_session_factory))
    for owner in (OWNER, OTHER):
        acc = await svc.create_account(owner, "BCA", AccountType.BANK, Decimal("100000"))
        await svc.add_expense(owner, Decimal("1000"), "kopi", account_id=acc.id)
    return pg_url


async def test_reset_only_touches_requested_owner(two_owners: str, tmp_path: Path) -> None:
    counts = await _load().reset(two_owners, OWNER, False, tmp_path)
    assert counts["finance_accounts"] == 1
    assert counts["finance_transactions"] == 1
    for table in ("finance_accounts", "finance_transactions", "finance_categories"):
        assert await _rows(two_owners, table, OWNER) == 0
        assert await _rows(two_owners, table, OTHER) > 0


async def test_reset_without_owner_clears_everyone(two_owners: str, tmp_path: Path) -> None:
    assert (await _load().reset(two_owners, None, False, tmp_path))["finance_accounts"] == 2
    assert await run_sql(two_owners, "SELECT count(*) FROM finance_transactions") == 0


async def test_reset_error_deletes_nothing(two_owners: str, tmp_path: Path) -> None:
    await run_sql(two_owners, "ALTER TABLE finance_budgets RENAME COLUMN owner_jid TO pemilik")
    with pytest.raises(DBAPIError):
        await _load().reset(two_owners, OWNER, False, tmp_path)
    for owner in (OWNER, OTHER):
        assert await _rows(two_owners, "finance_accounts", owner) == 1
        assert await _rows(two_owners, "finance_transactions", owner) == 1


async def test_reset_takes_dump_first(two_owners: str, empty_pg_url: str, tmp_path: Path) -> None:
    await _load().reset(two_owners, OWNER, False, tmp_path)
    [dump] = (tmp_path / "snapshots").glob("whatsapp-pre-reset-*.dump")
    restore_dump(dump, empty_pg_url)
    assert await _rows(empty_pg_url, "finance_accounts", OWNER) == 1


async def test_reset_is_aborted_when_dump_fails(
    two_owners: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PG_CLIENT_PREFIX", "/tidak/ada/perintah")
    with pytest.raises(BackupError):
        await _load().reset(two_owners, OWNER, False, tmp_path)
    assert await _rows(two_owners, "finance_accounts", OWNER) == 1


async def test_dry_run_changes_nothing(two_owners: str, tmp_path: Path) -> None:
    counts = await _load().reset(two_owners, OWNER, True, tmp_path)
    assert counts["finance_accounts"] == 1
    assert await _rows(two_owners, "finance_accounts", OWNER) == 1
    assert list(tmp_path.iterdir()) == []
