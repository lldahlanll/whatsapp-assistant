"""Isi API: angkanya sama dengan jawaban bot, dan tidak ada yang tertulis ke database."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from tests.pg import run_sql
from tests.test_finance_api.conftest import OWNER
from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.infrastructure.database.base import Base
from whatsapp_platform.shared.utils.timezone import LOCAL_TZ, month_bounds_utc, now_local

FOOD = "Makanan & Minuman"


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _previous(now: datetime) -> tuple[int, int]:
    return (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)


async def _seed(svc) -> dict[str, str]:
    now = now_local()
    start, _ = month_bounds_utc(now.year, now.month)
    bca = (await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("9000000"))).id
    gopay = (await svc.create_account(OWNER, "GoPay", AccountType.EWALLET, Decimal("450000.50"))).id
    await svc.create_account(OWNER, "Reksadana", AccountType.INVESTMENT, Decimal("3000000"))
    await svc.add_income(OWNER, Decimal("8000000"), "gaji", account_id=bca, date=start)  # tepat 00:00 WIB
    await svc.add_expense(OWNER, Decimal("111"), "bulan lalu", account_id=bca, date=start - timedelta(seconds=1))
    await svc.add_expense(OWNER, Decimal("720000"), "makan", FOOD, bca, start)
    for n in range(6):  # lebih dari lima kategori, karena laporan bot hanya menampilkan lima
        await svc.create_category(OWNER, f"Kategori {n}", "expense")
        await svc.add_expense(OWNER, Decimal(100 + n), category_name=f"Kategori {n}", account_id=bca, date=start)
    await svc.transfer(OWNER, Decimal("50000"), bca, gopay, "isi gopay", start)
    batal = await svc.add_expense(OWNER, Decimal("999"), "batal", account_id=bca, date=start)
    await svc.reverse_transaction(OWNER, batal.id)
    hapus = await svc.add_expense(OWNER, Decimal("998"), "hapus", account_id=bca, date=start)
    await svc.delete_transaction(OWNER, hapus.id)
    year, month = _previous(now)
    await svc.set_budget(OWNER, FOOD, Decimal("1000000"), month=month, year=year)
    return {"bca": bca, "gopay": gopay}


async def test_summary_matches_the_bot(client, svc) -> None:
    await _seed(svc)
    await svc.get_accounts(OWNER)  # Kas bawaan dibuat bot, bukan oleh API yang hanya membaca
    now = now_local()

    body = (await client.get("/v1/summary")).json()  # sebelum bot menyalin budget berulang

    balance = await svc.get_total_balance(OWNER)
    assert body["balance"] == {
        "total": _money(balance["total"]),
        "available": _money(balance["available_balance"]),
        "investment": _money(balance["investment_balance"]),
        "accounts": [
            {k: a[k] for k in ("id", "name", "type", "classification")} | {"balance": _money(a["balance"])}
            for a in balance["accounts"]
        ],
    }
    report = await svc.get_monthly_report(OWNER)
    expected = {
        "income": _money(report.total_income), "expense": _money(report.total_expense), "net": _money(report.net)
    }
    assert body["month"] == f"{now:%Y-%m}"
    assert body["cashflow"] == expected
    assert len(body["trend"]) == 6
    assert body["trend"][-1] == {"month": body["month"], **expected}
    assert body["trend"][-2]["expense"] == "111.00"
    assert body["categories"] == [
        {
            "id": c.category_id, "name": c.category_name, "icon": c.category_icon,
            "total": _money(c.total), "count": c.transaction_count,
        }
        for c in await svc.get_expense_summary(OWNER)
    ]
    assert len(body["categories"]) == 7
    [salary] = body["income_categories"]
    assert salary["total"] == expected["income"] == "8000000.00"
    assert salary["count"] == 1
    [budget] = await svc.list_budgets(OWNER)
    assert body["budgets"] == [
        {
            "category_id": budget.budget.category_id, "category": FOOD, "icon": "🍜", "amount": "1000000.00",
            "spent": "720000.00", "remaining": "280000.00", "percentage": 72.0, "status": "perhatian",
        }
    ]
    recent = await svc.get_recent_transactions(OWNER, limit=10)
    assert {t["id"] for t in body["recent_transactions"]} == {t.human_tx_id for t in recent}
    assert datetime.fromisoformat(body["generated_at"]).utcoffset() == timedelta(hours=7)


async def test_summary_of_a_past_month(client, svc) -> None:
    await _seed(svc)
    year, month = _previous(now_local())

    body = (await client.get("/v1/summary", params={"month": f"{year}-{month:02d}"})).json()

    assert body["cashflow"] == {"income": "0.00", "expense": "111.00", "net": "-111.00"}
    assert body["income_categories"] == []
    assert body["trend"][-1]["month"] == f"{year}-{month:02d}"
    assert [b["amount"] for b in body["budgets"]] == ["1000000.00"]
    assert body["balance"]["total"] == _money((await svc.get_total_balance(OWNER))["total"])


async def test_transaction_shape_and_paging(client, svc) -> None:
    ids = await _seed(svc)
    moment = datetime(2026, 12, 14, 8, 10, tzinfo=LOCAL_TZ).astimezone(UTC)
    tx = await svc.add_expense(OWNER, Decimal("25000"), "kopi susu", FOOD, ids["bca"], moment)

    body = (await client.get("/v1/transactions", params={"q": "kopi susu"})).json()
    assert body == {
        "items": [
            {
                "id": tx.human_tx_id, "type": "expense", "amount": "25000.00", "description": "kopi susu",
                "date": "2026-12-14T08:10:00+07:00", "account": "BCA", "transfer_to_account": None,
                "category": FOOD, "icon": "🍜",
            }
        ],
        "next_cursor": None,
    }

    everything = (await client.get("/v1/transactions", params={"limit": 100})).json()
    assert everything["next_cursor"] is None
    seen, cursor = [], None
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        page = (await client.get("/v1/transactions", params=params)).json()
        assert 1 <= len(page["items"]) <= 2
        seen += page["items"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == everything["items"]


async def test_transaction_filters(client, svc) -> None:
    ids = await _seed(svc)
    now = now_local()

    async def descriptions(**params) -> set[str]:
        items = (await client.get("/v1/transactions", params=params)).json()["items"]
        return {t["description"] for t in items}

    assert "bulan lalu" not in await descriptions(month=f"{now:%Y-%m}")
    assert await descriptions(type="transfer", account_id=ids["gopay"]) == {"isi gopay"}
    categories = (await client.get("/v1/filters")).json()["categories"]
    [food] = [c for c in categories if c["name"] == FOOD]
    assert food == {"id": food["id"], "name": FOOD, "icon": "🍜", "type": "expense"}
    assert await descriptions(category_id=food["id"]) == {"makan"}


async def test_filters_include_deleted_accounts(client, svc) -> None:
    await _seed(svc)
    lama = (await svc.create_account(OWNER, "Lama")).id
    await svc.delete_account(OWNER, lama)

    accounts = (await client.get("/v1/filters")).json()["accounts"]

    assert {"id": lama, "name": "Lama", "type": "cash", "active": False} in accounts
    assert [a["active"] for a in accounts].count(True) == 3
    balance = (await client.get("/v1/summary")).json()["balance"]
    assert lama not in {a["id"] for a in balance["accounts"]}


async def test_legacy_transaction_without_number_uses_internal_id(client, svc, pg_url) -> None:
    ids = await _seed(svc)
    tx = await svc.add_expense(OWNER, Decimal("1"), "lawas", account_id=ids["bca"])
    await run_sql(pg_url, "UPDATE finance_transactions SET human_tx_id = NULL WHERE id = :id", {"id": tx.id})

    [item] = (await client.get("/v1/transactions", params={"q": "lawas"})).json()["items"]
    assert item["id"] == tx.id


async def test_owner_without_data_gets_an_empty_answer(client) -> None:
    body = (await client.get("/v1/summary")).json()
    assert body["balance"] == {"total": "0.00", "available": "0.00", "investment": "0.00", "accounts": []}
    assert body["cashflow"] == {"income": "0.00", "expense": "0.00", "net": "0.00"}
    assert body["categories"] == body["income_categories"] == body["budgets"] == body["recent_transactions"] == []
    assert (await client.get("/v1/transactions")).json() == {"items": [], "next_cursor": None}
    assert (await client.get("/v1/filters")).json() == {"accounts": [], "categories": []}


async def test_nothing_is_written(client, svc, async_db_session_factory) -> None:
    await _seed(svc)

    async def snapshot() -> dict[str, tuple]:
        async with async_db_session_factory() as session:
            return {
                name: tuple((await session.execute(select(table).order_by(*table.primary_key))).all())
                for name, table in Base.metadata.tables.items()
            }

    before = await snapshot()
    for path in ("/v1/summary", "/v1/transactions", "/v1/filters", "/health"):
        assert (await client.get(path)).status_code == 200
    assert await snapshot() == before
