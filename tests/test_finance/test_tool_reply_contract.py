"""Hasil asli FinanceToolExecutor harus terbaca benar oleh template balasan dan oleh LLM."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.domain.entities.finance import (
    AccountType,
    CategoryType,
    FinanceAccount,
    FinanceCategory,
    FinanceTransaction,
    TransactionType,
)
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.infrastructure.ai.compact_formatter import compact_tool_result
from whatsapp_platform.infrastructure.ai.finance_fast_path import try_finance_mutation_fast_path
from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor

USER = JID.parse("628123456789@s.whatsapp.net")
GROUP = JID.parse("120363000000000000@g.us")
TX_TIME = datetime(2026, 12, 20, 5, 0, tzinfo=UTC)


def _account(name: str, balance: str) -> FinanceAccount:
    return FinanceAccount(
        id=f"acc-{name}", owner_jid=str(USER), name=name, account_type=AccountType.BANK,
        currency="IDR", balance=Decimal(balance), is_active=True, created_at=TX_TIME,
    )


def _tx(tx_type: TransactionType = TransactionType.EXPENSE, description: str = "kopi") -> FinanceTransaction:
    return FinanceTransaction(
        id="tx-1", human_tx_id="TXN-20261220-ABC123", owner_jid=str(USER), account_id="acc-BCA",
        transaction_type=tx_type, amount=Decimal("20000"), category_id=None, description=description,
        transaction_date=TX_TIME, transfer_to_account_id=None, created_at=TX_TIME, account_name="BCA",
    )


@pytest.fixture
def svc() -> AsyncMock:
    service = AsyncMock()
    service._repo = AsyncMock()
    service.get_budget_alert.return_value = None
    service.get_accounts.return_value = [_account("BCA", "80000"), _account("GoPay", "70000")]
    service.get_categories.return_value = [
        FinanceCategory(
            id="cat-1", owner_jid=str(USER), name="Makanan & Minuman", category_type=CategoryType.EXPENSE,
            icon="", is_default=True, created_at=TX_TIME,
        )
    ]
    return service


async def _run(svc: AsyncMock, tool: str, args: dict, chat: JID = USER) -> str:
    return await FinanceToolExecutor(svc).execute(tool, args, USER, chat, message_id="m1")


def _setup_transfer(svc: AsyncMock) -> dict:
    accounts = [_account("BCA", "80000"), _account("GoPay", "0")]
    svc.find_account_by_name.side_effect = accounts
    svc._repo.get_account_by_id.side_effect = accounts
    svc.transfer.return_value = _tx(TransactionType.TRANSFER, "isi gopay")
    return {"amount": 20000, "from_account_name": "BCA", "to_account_name": "GoPay"}


async def test_transfer_reply_shows_accounts_note_and_balances(svc: AsyncMock) -> None:
    raw = await _run(svc, "finance_transfer", _setup_transfer(svc))
    reply = try_finance_mutation_fast_path("finance_transfer", raw) or ""
    assert "Dari Rekening: BCA" in reply
    assert "Ke Rekening: GoPay" in reply
    assert "Catatan: isi gopay" in reply
    assert "Saldo BCA: Rp 80.000" in reply
    assert "Saldo GoPay: Rp 0" in reply


async def test_transfer_reply_in_group_hides_balances(svc: AsyncMock) -> None:
    raw = await _run(svc, "finance_transfer", _setup_transfer(svc), chat=GROUP)
    reply = try_finance_mutation_fast_path("finance_transfer", raw, is_group=True) or ""
    assert "Dari Rekening: BCA" in reply
    assert "Saldo" not in reply


async def test_transfer_template_itself_hides_balances_in_group(svc: AsyncMock) -> None:
    raw = await _run(svc, "finance_transfer", _setup_transfer(svc))
    assert "Saldo" not in (try_finance_mutation_fast_path("finance_transfer", raw, is_group=True) or "")


async def test_transaction_detail_gives_llm_the_id_account_and_date(svc: AsyncMock) -> None:
    svc.search_transactions.return_value = [_tx()]
    raw = await _run(svc, "finance_get_transaction_detail", {"keyword": "kopi"})
    [tx] = json.loads(compact_tool_result("finance_get_transaction_detail", raw))["transactions"]
    assert tx["transaction_id"] == "TXN-20261220-ABC123"
    assert tx["account"] == "BCA"
    assert tx["date"] == "2026-12-20"


async def test_five_transaction_details_fit_in_tool_result_budget(svc: AsyncMock) -> None:
    svc.search_transactions.return_value = [_tx(description="kopi susu gula aren")] * 5
    raw = await _run(svc, "finance_get_transaction_detail", {"keyword": "kopi"})
    compact = json.loads(compact_tool_result("finance_get_transaction_detail", raw, max_chars=1000))
    assert len(compact["transactions"]) == 5


async def test_delete_budget_reply_names_the_category(svc: AsyncMock) -> None:
    raw = await _run(svc, "finance_delete_budget", {"category_name": "Hiburan"})
    assert "*Hiburan*" in (try_finance_mutation_fast_path("finance_delete_budget", raw) or "")


@pytest.mark.parametrize("kind", ["expense", "income"])
async def test_zero_balance_is_still_shown(svc: AsyncMock, kind: str) -> None:
    getattr(svc, f"add_{kind}").return_value = _tx(TransactionType(kind))
    svc._repo.get_account_by_id.return_value = _account("BCA", "0")
    raw = await _run(svc, f"finance_add_{kind}", {"amount": 20000})
    assert "Saldo Terkini: Rp 0" in (try_finance_mutation_fast_path(f"finance_add_{kind}", raw) or "")


@pytest.mark.parametrize(
    ("args", "code", "known_name"),
    [
        ({"account_name": "Mandiri"}, "ACCOUNT_NOT_FOUND", "GoPay"),
        ({"category_name": "Hobi"}, "CATEGORY_NOT_FOUND", "Makanan & Minuman"),
    ],
)
async def test_history_with_unknown_filter_is_an_error_not_all_transactions(
    svc: AsyncMock, args: dict, code: str, known_name: str
) -> None:
    svc.find_account_by_name.return_value = None
    # Kata yang bukan kategori dicari di catatan dulu; di sini tidak ada catatan yang cocok.
    svc.get_recent_transactions.side_effect = lambda *_a, **kw: [] if kw.get("keyword") else [_tx()]
    raw = await _run(svc, "finance_get_transactions", args)
    data = json.loads(raw)
    assert data["error_code"] == code
    assert known_name in data["message"]
    # Bukan "belum ada transaksi": LLM yang menjelaskan atau mencoba lagi dengan nama yang benar.
    assert try_finance_mutation_fast_path("finance_get_transactions", raw) is None


async def test_history_with_known_category_is_filtered(svc: AsyncMock) -> None:
    svc.get_recent_transactions.return_value = [_tx()]
    await _run(svc, "finance_get_transactions", {"category_name": "makan"})
    assert svc.get_recent_transactions.call_args.kwargs["category_id"] == "cat-1"


@pytest.mark.parametrize("tool", ["finance_delete_transaction", "finance_update_transaction"])
async def test_transaction_id_with_typographic_hyphens_is_found(svc: AsyncMock, tool: str) -> None:
    """LLM kadang menulis ID dengan U+2011, bukan tanda hubung biasa."""
    svc._repo.get_transaction_by_id.return_value = _tx()
    svc.correct_transaction.return_value = _tx()
    await _run(svc, tool, {"transaction_id": "TXN\u201120261220\u2011ABC123", "new_amount": 5000})
    svc._repo.get_transaction_by_id.assert_awaited_with("TXN-20261220-ABC123", str(USER))
