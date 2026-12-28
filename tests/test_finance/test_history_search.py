"""Riwayat bisa dicari dengan kata di catatan dan menampilkan total untuk hasil yang disaring."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.ai.finance_fast_path import try_finance_mutation_fast_path
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor
from whatsapp_platform.shared.utils.timezone import now_local

USER = JID.parse("628123456789@s.whatsapp.net")
TOOL = "finance_get_transactions"


@pytest.fixture
async def executor(async_db_session_factory) -> FinanceToolExecutor:
    svc = FinanceService(SQLAlchemyFinanceRepository(async_db_session_factory))
    bca = await svc.create_account(str(USER), "BCA", AccountType.BANK, Decimal(1_000_000))
    now = datetime.now(UTC)
    for desc, amount, days in (
        ("kopi susu", 18_000, 0), ("bensin", 50_000, 1), ("beli Kopi", 12_000, 70), ("diskon 50%", 9_000, 0),
    ):
        await svc.add_expense(str(USER), Decimal(amount), desc, None, bca.id, date=now - timedelta(days=days))
    return FinanceToolExecutor(svc)


async def _run(executor: FinanceToolExecutor, **args) -> tuple[dict, str]:
    raw = await executor.execute(TOOL, args, USER, USER, message_id="m1")
    return json.loads(raw), try_finance_mutation_fast_path(TOOL, raw) or ""


def _notes(data: dict) -> list[str]:
    return [t["description"] for t in data["transactions"]]


async def test_keyword_searches_notes_across_months(executor: FinanceToolExecutor) -> None:
    data, reply = await _run(executor, keyword="kopi")
    assert _notes(data) == ["kopi susu", "beli Kopi"]
    assert "kopi" in reply.splitlines()[0].lower()
    assert "Total pengeluaran: Rp 30.000" in reply


async def test_keyword_with_explicit_month_stays_in_that_month(executor: FinanceToolExecutor) -> None:
    today = now_local()
    data, _ = await _run(executor, keyword="kopi", month=today.month, year=today.year)
    assert _notes(data) == ["kopi susu"]


async def test_percent_sign_is_not_a_wildcard(executor: FinanceToolExecutor) -> None:
    data, _ = await _run(executor, keyword="%")
    assert _notes(data) == ["diskon 50%"]


async def test_word_sent_as_category_falls_back_to_notes(executor: FinanceToolExecutor) -> None:
    data, _ = await _run(executor, category_name="kopi")
    assert _notes(data) == ["kopi susu", "beli Kopi"]


async def test_unknown_word_as_category_is_still_an_error(executor: FinanceToolExecutor) -> None:
    data, _ = await _run(executor, category_name="helikopter")
    assert data["status"] == "error"


async def test_keyword_without_match_says_so(executor: FinanceToolExecutor) -> None:
    _, reply = await _run(executor, keyword="helikopter")
    assert "helikopter" in reply
    assert "Belum ada transaksi yang tercatat" not in reply


async def test_day_filter_shows_the_date_and_total(executor: FinanceToolExecutor) -> None:
    day = (now_local() - timedelta(days=1)).strftime("%Y-%m-%d")
    data, reply = await _run(executor, date_from=day, date_to=day)
    assert _notes(data) == ["bensin"]
    assert "Total pengeluaran: Rp 50.000" in reply


async def test_cut_off_list_shows_no_misleading_total(executor: FinanceToolExecutor) -> None:
    _, reply = await _run(executor, keyword="kopi", limit=1)
    assert "Total" not in reply


async def test_plain_history_is_unchanged(executor: FinanceToolExecutor) -> None:
    _, reply = await _run(executor, date_from=None)
    assert "Total" not in reply
