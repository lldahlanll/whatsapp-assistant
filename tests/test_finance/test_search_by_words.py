"""Nama transaksi dicari per kata: urutan bebas, tanda baca dan spasi di dalam nama diabaikan."""

import json
from decimal import Decimal

import pytest

from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor

USER = JID.parse("628123456789@s.whatsapp.net")
SPBU = "SPBU Pertamina Tanggul Bangsalsari 5468117"
NOTES = ("GO-PAY Customer", SPBU, "Toko Pinang", "kopi susu", "McDonald's", "Indo Maret", "diskon 50%")


@pytest.fixture
async def executor(async_db_session_factory) -> FinanceToolExecutor:
    svc = FinanceService(SQLAlchemyFinanceRepository(async_db_session_factory))
    bca = await svc.create_account(str(USER), "BCA", AccountType.BANK, Decimal(1_000_000))
    for note in NOTES:
        await svc.add_expense(str(USER), Decimal(10_000), note, None, bca.id)
    return FinanceToolExecutor(svc)


@pytest.mark.parametrize("tool", ["finance_get_transaction_detail", "finance_get_transactions"])
async def test_search_by_words(executor: FinanceToolExecutor, tool: str) -> None:
    expected = {
        "Gopay customer": ["GO-PAY Customer"],
        "customer gopay": ["GO-PAY Customer"],
        "go pay": ["GO-PAY Customer"],
        "GO-PAY Customer": ["GO-PAY Customer"],
        "spbu pertamina bangsalsari": [SPBU],
        "bangsal": [SPBU],
        "mcdonalds": ["McDonald's"],
        "indomaret": ["Indo Maret"],
        "kopi": ["kopi susu"],  # bukan "Toko Pinang"
        "susu": ["kopi susu"],
        "%": ["diskon 50%"],
        "diskon 50%": ["diskon 50%"],
        "_": [],
        "kopi bensin": [],  # semua kata harus ada
        ".*": [],
    }
    found = {}
    for keyword in expected:
        raw = await executor.execute(tool, {"keyword": keyword}, USER, USER, message_id="m1")
        found[keyword] = [t["description"] for t in json.loads(raw)["transactions"]]
    assert found == expected


async def test_transaction_id_is_still_found(executor: FinanceToolExecutor) -> None:
    async def detail(keyword: str) -> list[dict]:
        raw = await executor.execute("finance_get_transaction_detail", {"keyword": keyword}, USER, USER)
        return json.loads(raw)["transactions"]

    tx = (await detail("susu"))[0]
    assert await detail(tx["transaction_id"].lower()) == [tx]
