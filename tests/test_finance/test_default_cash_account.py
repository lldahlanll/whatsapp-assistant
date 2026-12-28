"""Setiap user punya rekening Kas bersaldo 0 tanpa harus membuatnya; "cash"/"tunai" merujuk ke sana."""

import asyncio
import json
from decimal import Decimal

import pytest

from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.features.finance.service import AccountRequiredError, FinanceService
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor

USER = JID.parse("628123456789@s.whatsapp.net")
OWNER = str(USER)


@pytest.fixture
def svc(async_db_session_factory) -> FinanceService:
    return FinanceService(SQLAlchemyFinanceRepository(async_db_session_factory))


async def _balances(svc: FinanceService) -> dict[str, int]:
    return {a.name: int(a.balance) for a in await svc.get_accounts(OWNER)}


async def _run(svc: FinanceService, tool: str, **args) -> dict:
    return json.loads(await FinanceToolExecutor(svc).execute(tool, args, USER, USER, message_id="m1"))


async def test_new_user_has_an_empty_cash_account(svc: FinanceService) -> None:
    (kas,) = await svc.get_accounts(OWNER)
    assert (kas.name, kas.account_type, kas.balance) == ("Kas", AccountType.CASH, 0)


async def test_existing_user_gets_cash_next_to_other_accounts(svc: FinanceService) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(100_000))
    assert await _balances(svc) == {"BCA": 100_000, "Kas": 0}


@pytest.mark.parametrize(("name", "kind"), [("Dompet", AccountType.CASH), ("Tunai", AccountType.BANK)])
async def test_no_second_cash_account(svc: FinanceService, name: str, kind: AccountType) -> None:
    await svc.create_account(OWNER, name, kind, Decimal(5_000))
    assert await _balances(svc) == {name: 5_000}


async def test_simultaneous_first_messages_create_only_one(svc: FinanceService) -> None:
    await svc.get_categories(OWNER)
    await asyncio.gather(*(svc.get_accounts(OWNER) for _ in range(5)))
    assert await _balances(svc) == {"Kas": 0}


async def test_deleted_cash_account_does_not_come_back(svc: FinanceService) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(100_000))
    await svc.delete_account(OWNER, "Kas")
    assert await _balances(svc) == {"BCA": 100_000}


@pytest.mark.parametrize("name", ["kas", "Cash"])
async def test_creating_cash_with_a_balance_fills_the_default_one(svc: FinanceService, name: str) -> None:
    await svc.get_accounts(OWNER)
    await svc.create_account(OWNER, name, AccountType.BANK, Decimal(300_000))
    assert await _balances(svc) == {"Kas": 300_000}


async def test_single_real_account_is_still_used_without_asking(svc: FinanceService) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(100_000))
    tx = await svc.add_expense(OWNER, Decimal(28_000), "nasi padang")
    assert tx.account_name == "BCA"


async def test_bot_asks_once_cash_is_in_use(svc: FinanceService) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(100_000))
    await svc.create_account(OWNER, "Kas", AccountType.CASH, Decimal(50_000))
    with pytest.raises(AccountRequiredError):
        await svc.add_expense(OWNER, Decimal(28_000), "nasi padang")


@pytest.mark.parametrize("word", ["cash", "tunai", "uang tunai", "KAS"])
async def test_cash_words_mean_the_cash_account(svc: FinanceService, word: str) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(100_000))
    data = await _run(svc, "finance_add_income", amount=200_000, description="dikasih om", account_name=word)
    assert data["status"] == "success"
    assert await _balances(svc) == {"BCA": 100_000, "Kas": 200_000}


async def test_cash_withdrawal_moves_money_to_cash(svc: FinanceService) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(500_000))
    data = await _run(
        svc, "finance_transfer", amount=200_000, from_account_name="BCA", to_account_name="tunai"
    )
    assert data["status"] == "success"
    assert await _balances(svc) == {"BCA": 300_000, "Kas": 200_000}


async def test_transfer_to_a_person_points_to_the_expense_tool(svc: FinanceService) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(900_000))
    data = await _run(svc, "finance_transfer", amount=500_000, from_account_name="BCA", to_account_name="Ibu")
    assert data["status"] == "error"
    assert "finance_add_expense" in data["message"]
    assert (await _balances(svc))["BCA"] == 900_000


@pytest.mark.parametrize("wallet", ["OVO", "bank mandiri", "rekening tabungan"])
async def test_transfer_to_an_unregistered_wallet_is_not_an_expense(svc: FinanceService, wallet: str) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(900_000))
    data = await _run(svc, "finance_transfer", amount=100_000, from_account_name="BCA", to_account_name=wallet)
    assert data["status"] == "error"
    assert "finance_add_expense" not in data["message"]


async def test_transfer_from_a_person_points_to_the_income_tool(svc: FinanceService) -> None:
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(0))
    data = await _run(svc, "finance_transfer", amount=100_000, from_account_name="Ibu", to_account_name="BCA")
    assert "finance_add_income" in data["message"]
