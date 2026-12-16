"""Query baca untuk API keuangan: angkanya harus sama dengan yang dijawab bot, tanpa menulis apa pun."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

from whatsapp_platform.domain.entities.finance import AccountType, BudgetProgress, TransactionType
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.database.models import FinanceBudgetModel, FinanceTransactionModel
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.shared.utils.timezone import LOCAL_TZ, now_local

OWNER = "628111@s.whatsapp.net"
OTHER = "628222@s.whatsapp.net"
FOOD = "Makanan & Minuman"


@pytest.fixture
def repo(async_db_session_factory) -> SQLAlchemyFinanceRepository:
    return SQLAlchemyFinanceRepository(async_db_session_factory)


@pytest.fixture
def svc(repo: SQLAlchemyFinanceRepository) -> FinanceService:
    return FinanceService(repo)


def _wib(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=LOCAL_TZ).astimezone(UTC)


def _prev_month() -> tuple[int, int]:
    now = now_local()
    return (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)


async def _account(svc: FinanceService, name: str, owner: str = OWNER) -> str:
    return (await svc.create_account(owner, name, AccountType.BANK, Decimal("10000000"))).id


# ── Tren ──────────────────────────────────────────────────────────────────────


async def test_trend_matches_monthly_summary_across_year_boundary(svc, repo) -> None:
    bca = await _account(svc, "BCA")
    gopay = await _account(svc, "GoPay")
    await svc.add_income(OWNER, Decimal("500"), account_id=bca, date=_wib(2025, 12, 31, 23, 59))
    await svc.add_expense(OWNER, Decimal("70"), account_id=bca, date=_wib(2026, 1, 1, 0, 0))
    await svc.add_expense(OWNER, Decimal("30.50"), account_id=bca, date=_wib(2026, 2, 28, 23, 59))
    await svc.transfer(OWNER, Decimal("9999"), bca, gopay, date=_wib(2026, 2, 10))
    batal = await svc.add_income(OWNER, Decimal("8888"), account_id=bca, date=_wib(2026, 2, 11))
    await svc.reverse_transaction(OWNER, batal.id)
    await svc.add_income(OTHER, Decimal("7777"), account_id=await _account(svc, "X", OTHER), date=_wib(2026, 2, 1))

    trend = await repo.get_monthly_trend(OWNER, 2026, 3)

    assert [(m.year, m.month) for m in trend] == [(2025, 10), (2025, 11), (2025, 12), (2026, 1), (2026, 2), (2026, 3)]
    for month in trend:
        expected = await repo.get_monthly_summary(OWNER, month.year, month.month)
        assert (month.total_income, month.total_expense, month.net) == (
            expected.total_income, expected.total_expense, expected.net
        )
    assert [m.net for m in trend] == [0, 0, 500, -70, Decimal("-30.50"), 0]


# ── Budget berulang ───────────────────────────────────────────────────────────


def _budget_view(items: list[BudgetProgress]) -> set[tuple]:
    return {
        (p.budget.category_name, p.budget.amount, p.budget.month, p.budget.year, p.spent, p.remaining, p.status)
        for p in items
    }


async def test_recurring_budgets_are_shown_without_being_saved(svc, repo, async_db_session_factory) -> None:
    year, month = _prev_month()
    now = now_local()
    await svc.set_budget(OWNER, "makan", Decimal("1000000"), month=month, year=year)
    await svc.set_budget(OWNER, "transport", Decimal("300000"), month=month, year=year)
    await svc.set_budget(OWNER, "belanja", Decimal("200000"), month=month, year=year, recurring=False)
    await svc.add_expense(
        OWNER, Decimal("720000"), category_name=FOOD, account_id=await _account(svc, "BCA"), date=datetime.now(UTC)
    )

    async def count() -> int:
        async with async_db_session_factory() as session:
            return await session.scalar(select(func.count()).select_from(FinanceBudgetModel))

    before = await count()
    shown = await repo.list_budgets_with_progress(OWNER, now.month, now.year, include_recurring=True)
    assert await count() == before
    assert await repo.list_budgets_with_progress(OWNER, now.month, now.year) == []

    assert sorted(p.spent for p in shown) == [0, Decimal("720000")]
    assert _budget_view(shown) == _budget_view(await svc.list_budgets(OWNER))


async def test_recurring_budget_does_not_duplicate_this_months_budget(svc, repo) -> None:
    year, month = _prev_month()
    now = now_local()
    await svc.set_budget(OWNER, "makan", Decimal("1000000"), month=month, year=year)
    await svc.set_budget(OWNER, "makan", Decimal("700000"))

    shown = await repo.list_budgets_with_progress(OWNER, now.month, now.year, include_recurring=True)

    assert [p.budget.amount for p in shown] == [Decimal("700000")]


# ── Daftar transaksi ──────────────────────────────────────────────────────────


async def _read_all(repo, limit: int, between_pages=None) -> list[str]:
    seen: list[str] = []
    before = None
    while page := await repo.find_transactions(OWNER, before=before, limit=limit):
        seen += [t.id for t in page]
        before = (page[-1].transaction_date, page[-1].id)
        if between_pages:
            await between_pages()
            between_pages = None
    return seen


async def test_pages_have_no_gaps_or_duplicates_when_times_are_equal(svc, repo) -> None:
    bca = await _account(svc, "BCA")
    same = _wib(2026, 12, 1)
    ids = {(await svc.add_expense(OWNER, Decimal(n + 1), account_id=bca, date=same)).id for n in range(7)}

    async def new_transaction() -> None:
        await svc.add_expense(OWNER, Decimal("99"), account_id=bca, date=same + timedelta(days=1))

    seen = await _read_all(repo, limit=3, between_pages=new_transaction)

    assert len(seen) == 7
    assert set(seen) == ids


async def test_filters_can_be_combined(svc, repo) -> None:
    bca, gopay = await _account(svc, "BCA"), await _account(svc, "GoPay")
    day = _wib(2026, 12, 5)
    kopi = await svc.add_expense(OWNER, Decimal("25"), "Kopi 50% off", FOOD, bca, day)
    await svc.add_expense(OWNER, Decimal("26"), "kopi 500 gram", FOOD, bca, _wib(2026, 11, 5))
    await svc.add_income(OWNER, Decimal("27"), "kopi terjual", account_id=gopay, date=day)
    move = await svc.transfer(OWNER, Decimal("28"), bca, gopay, "pindah", day)

    async def ids(**filters) -> set[str]:
        return {t.id for t in await repo.find_transactions(OWNER, **filters)}

    assert len(await ids(keyword="KOPI")) == 3
    assert await ids(keyword="50%") == {kopi.id}
    assert await ids(keyword="k_pi") == set()
    assert await ids(keyword=kopi.human_tx_id.lower()) == {kopi.id}
    assert await ids(keyword="kopi", transaction_type="expense", start=_wib(2026, 12, 1), end=_wib(2027, 1, 1)) == {
        kopi.id
    }
    assert len(await ids(category_id=kopi.category_id)) == 2
    assert move.id in await ids(account_id=gopay)  # transfer masuk
    assert move.id in await ids(account_id=bca)
    [found] = await repo.find_transactions(OWNER, transaction_type="transfer")
    assert (found.account_name, found.transfer_to_account_name) == ("BCA", "GoPay")


async def test_month_end_is_exclusive(svc, repo) -> None:
    bca = await _account(svc, "BCA")
    await svc.add_expense(OWNER, Decimal("1"), account_id=bca, date=_wib(2027, 1, 1, 0, 0))
    assert await repo.find_transactions(OWNER, start=_wib(2026, 12, 1), end=_wib(2027, 1, 1)) == []


async def test_cancelled_deleted_and_foreign_transactions_are_hidden(svc, repo) -> None:
    bca = await _account(svc, "BCA")
    keep = await svc.add_expense(OWNER, Decimal("1"), account_id=bca)
    for action in (svc.reverse_transaction, svc.delete_transaction):
        await action(OWNER, (await svc.add_expense(OWNER, Decimal("2"), account_id=bca)).id)
    await svc.add_expense(OTHER, Decimal("3"), account_id=await _account(svc, "X", OTHER))

    assert [t.id for t in await repo.find_transactions(OWNER)] == [keep.id]


# ── Rekening & kategori ───────────────────────────────────────────────────────


async def test_inactive_accounts_only_on_request(svc, repo) -> None:
    await _account(svc, "BCA")
    lama = (await svc.create_account(OWNER, "Lama")).id
    await svc.delete_account(OWNER, lama)

    assert lama not in {a.id for a in await repo.get_accounts(OWNER)}
    assert {a.id: a.is_active for a in await repo.get_accounts(OWNER, include_inactive=True)}[lama] is False


async def test_category_summary_has_category_id(svc, repo, async_db_session_factory) -> None:
    bca = await _account(svc, "BCA")
    tx = await svc.add_expense(OWNER, Decimal("5"), category_name=FOOD, account_id=bca, date=_wib(2026, 12, 2))
    lain = await svc.add_expense(OWNER, Decimal("1"), category_name="transport", account_id=bca, date=_wib(2026, 12, 2))
    async with async_db_session_factory() as session:
        await session.execute(
            update(FinanceTransactionModel).where(FinanceTransactionModel.id == lain.id).values(category_id=None)
        )
        await session.commit()

    summary = await repo.get_category_summary(OWNER, _wib(2026, 12, 1), _wib(2027, 1, 1))

    assert [(c.category_id, c.total) for c in summary] == [(tx.category_id, Decimal("5")), (None, Decimal("1"))]


async def test_category_summary_of_income(svc, repo) -> None:
    bca = await _account(svc, "BCA")
    gaji = await svc.add_income(OWNER, Decimal("700"), "gaji", "Gaji", bca, _wib(2026, 12, 2))
    await svc.add_income(OWNER, Decimal("300"), "gaji", "Gaji", bca, _wib(2026, 12, 3))
    bonus = await svc.add_income(OWNER, Decimal("50"), "bonus", "Bonus", bca, _wib(2026, 12, 4))
    batal = await svc.add_income(OWNER, Decimal("999"), "batal", "Bonus", bca, _wib(2026, 12, 5))
    await svc.reverse_transaction(OWNER, batal.id)
    await svc.add_expense(OWNER, Decimal("5"), category_name=FOOD, account_id=bca, date=_wib(2026, 12, 2))
    await svc.add_income(OWNER, Decimal("7"), "bulan depan", "Gaji", bca, _wib(2027, 1, 1))

    summary = await repo.get_category_summary(
        OWNER, _wib(2026, 12, 1), _wib(2027, 1, 1), TransactionType.INCOME
    )

    assert [(c.category_id, c.total, c.transaction_count) for c in summary] == [
        (gaji.category_id, Decimal("1000"), 2), (bonus.category_id, Decimal("50"), 1)
    ]
