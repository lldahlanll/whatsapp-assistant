"""Integritas data finance di bawah konkurensi (pesan yang diproses bersamaan).

Memakai PostgreSQL sungguhan dengan beberapa koneksi agar perilaku kunci sama dengan produksi.
"""

import asyncio
import dataclasses
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from tests.pg import restore_dump, run_sql
from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.exceptions import FinanceTransactionConflictError
from whatsapp_platform.features.finance.default_categories import ALL_DEFAULT_CATEGORIES
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory
from whatsapp_platform.infrastructure.database.pg_backup import snapshot_database
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository

OWNER = "628111222333@s.whatsapp.net"


@pytest.fixture
async def env(pg_url: str, tmp_path: Path):
    engine, factory = create_engine_and_session_factory(pg_url)
    repo = SQLAlchemyFinanceRepository(
        factory, pre_destructive_snapshot=lambda reason: snapshot_database(pg_url, tmp_path, reason)
    )
    yield FinanceService(repo), repo, engine, tmp_path
    await engine.dispose()


async def test_concurrent_first_use_does_not_duplicate_default_categories(env) -> None:
    svc, repo, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("1000000"))

    results = await asyncio.gather(
        *[
            svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id, idempotency_key=f"wa:M{i}:x")
            for i in range(4)
        ],
        return_exceptions=True,
    )

    assert all(not isinstance(r, Exception) for r in results), results
    categories = await repo.get_categories(OWNER)
    assert len(categories) == len(ALL_DEFAULT_CATEGORIES)
    assert len({(c.category_type, c.name) for c in categories}) == len(categories)
    # Pengguna tetap bisa mencatat setelahnya (dulu: MultipleResultsFound selamanya).
    await svc.add_expense(OWNER, Decimal("5000"), "kopi", account_id=acc.id, idempotency_key="wa:after:x")


async def test_same_message_processed_concurrently_is_recorded_once(env) -> None:
    svc, _, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    await svc.ensure_defaults(OWNER)

    results = await asyncio.gather(
        *[
            svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id, idempotency_key="wa:MSG1:abc")
            for _ in range(5)
        ]
    )

    assert len({tx.id for tx in results}) == 1
    assert len(await svc.get_recent_transactions(OWNER, limit=20)) == 1
    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("90000")


async def test_idempotency_key_is_scoped_per_owner(env) -> None:
    svc, _, _, _ = env
    other = "628999@s.whatsapp.net"
    a = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    b = await svc.create_account(other, "BCA", AccountType.BANK, Decimal("100000"))

    t1 = await svc.add_expense(OWNER, Decimal("1000"), "x", account_id=a.id, idempotency_key="wa:SAME:k")
    t2 = await svc.add_expense(other, Decimal("1000"), "x", account_id=b.id, idempotency_key="wa:SAME:k")

    assert t1.id != t2.id


async def test_edit_cannot_apply_to_reversed_transaction(env) -> None:
    svc, repo, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    tx = await svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id)
    await svc.reverse_transaction(OWNER, tx.id)

    stale = dataclasses.replace(tx, amount=Decimal("20000"))
    with pytest.raises(FinanceTransactionConflictError):
        await repo.update_transaction_atomic(stale, {acc.id: Decimal("-10000")}, original=tx)

    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("100000")


async def test_reverse_rejects_stale_amount_after_concurrent_edit(env) -> None:
    svc, repo, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    tx = await svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id)
    # Edit menang lebih dulu: amount di DB jadi 15.000.
    edited = dataclasses.replace(tx, amount=Decimal("15000"))
    await repo.update_transaction_atomic(edited, {acc.id: Decimal("-5000")}, original=tx)

    # Reversal yang dihitung dari data lama (10.000) harus ditolak, bukan membuat saldo salah.
    stale_reversal = dataclasses.replace(tx, id="rev-1", human_tx_id=None, idempotency_key=None, reversal_of_id=tx.id)
    with pytest.raises(FinanceTransactionConflictError):
        await repo.reverse_transaction_atomic(tx.id, OWNER, stale_reversal, {acc.id: Decimal("10000")})

    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("85000")


async def test_reset_takes_snapshot_first_and_snapshot_is_restorable(env, empty_pg_url: str) -> None:
    svc, _, _, tmp_path = env
    await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))

    await svc.reset_all_data(OWNER)

    snapshots = list((tmp_path / "snapshots").glob("whatsapp-pre-reset-*.dump"))
    assert len(snapshots) == 1
    restore_dump(snapshots[0], empty_pg_url)
    count = "SELECT count(*) FROM finance_accounts WHERE owner_jid = :o"
    assert await run_sql(empty_pg_url, count, {"o": OWNER}) == 1
    assert [(a.name, a.balance) for a in await svc.get_accounts(OWNER)] == [("Kas", 0)]  # hanya Kas bawaan


async def test_reset_is_aborted_when_snapshot_fails(env) -> None:
    svc, _, engine, _ = env
    from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory as _factory

    def boom(_reason: str):
        raise OSError("disk full")

    second_engine, factory = _factory(engine.url.render_as_string(hide_password=False))
    try:
        failing = FinanceService(SQLAlchemyFinanceRepository(factory, pre_destructive_snapshot=boom))
        await failing.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))

        with pytest.raises(OSError):
            await failing.reset_all_data(OWNER)
    finally:
        await second_engine.dispose()

    assert "BCA" in {a.name for a in await svc.get_accounts(OWNER)}


# ── Soft delete ──────────────────────────────────────────────────────────────


async def test_delete_transaction_keeps_row_for_audit_and_restores_balance(env) -> None:
    svc, _, engine, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    tx = await svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id)

    assert await svc.delete_transaction(OWNER, tx.id) is True

    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("100000")
    assert await svc.get_recent_transactions(OWNER, limit=20) == []
    async with engine.connect() as conn:
        query = text("SELECT deleted_at, is_reversed FROM finance_transactions WHERE id = :i")
        row = (await conn.execute(query, {"i": tx.id})).one()
    assert row.deleted_at is not None and row.is_reversed


async def test_deleted_transaction_cannot_be_deleted_or_found_again(env) -> None:
    from whatsapp_platform.features.finance.service import TransactionNotFoundError

    svc, _, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    tx = await svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id)
    await svc.delete_transaction(OWNER, tx.id)

    with pytest.raises(TransactionNotFoundError):
        await svc.delete_transaction(OWNER, tx.id)
    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("100000")


async def test_concurrent_deletes_restore_balance_only_once(env) -> None:
    svc, repo, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    tx = await svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id)

    results = await asyncio.gather(*[repo.delete_transaction(tx.id, OWNER) for _ in range(4)])

    assert sorted(results) == [False, False, False, True]
    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("100000")


# ── Nominal & presisi ────────────────────────────────────────────────────────


@pytest.mark.parametrize("bad", [Decimal("0"), Decimal("-5"), Decimal("NaN"), Decimal("Infinity"), Decimal("1E+13")])
async def test_invalid_amounts_are_rejected(env, bad: Decimal) -> None:
    from whatsapp_platform.features.finance.service import InvalidAmountError

    svc, _, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    with pytest.raises(InvalidAmountError):
        await svc.add_expense(OWNER, bad, "x", account_id=acc.id)


async def test_amount_is_rounded_to_two_decimals(env) -> None:
    svc, _, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100"))
    tx = await svc.add_expense(OWNER, Decimal("10.005"), "x", account_id=acc.id)
    assert tx.amount == Decimal("10.01")


async def test_float_drift_does_not_reject_spending_exact_balance(env) -> None:
    svc, _, _, _ = env
    acc = await svc.create_account(OWNER, "Kas", AccountType.CASH, Decimal("0"))
    for _ in range(8):
        await svc.add_income(OWNER, Decimal("0.10"), "x", account_id=acc.id)

    # 8 x 0.1 = 0.7999999999999999 sebagai float; pengeluaran 0.80 harus tetap lolos.
    await svc.add_expense(OWNER, Decimal("0.80"), "x", account_id=acc.id)
    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("0.00")


def test_expired_pending_confirmations_are_pruned(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    from whatsapp_platform.infrastructure.finance import tool_executor as mod

    executor = mod.FinanceToolExecutor(MagicMock())
    clock = {"t": 1000.0}
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock["t"])
    executor._confirmed_by_user("a", "reset_data", "all", "m1", False)
    assert len(executor._pending_confirmations) == 1

    clock["t"] += mod._CONFIRMATION_TTL_SECONDS + 1
    executor._confirmed_by_user("b", "reset_data", "all", "m2", False)

    assert list(executor._pending_confirmations) == [("b", "reset_data", "all")]


# ── Penulisan bersamaan (PostgreSQL mengizinkan banyak penulis sekaligus) ────


async def test_opposite_transfers_do_not_deadlock(env) -> None:
    svc, _, _, _ = env
    bca = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("1000000"))
    bri = await svc.create_account(OWNER, "BRI", AccountType.BANK, Decimal("1000000"))

    results = await asyncio.gather(
        *[
            svc.transfer(OWNER, Decimal("1000"), *((bca.id, bri.id) if i % 2 else (bri.id, bca.id)))
            for i in range(40)
        ],
        return_exceptions=True,
    )

    assert [r for r in results if isinstance(r, Exception)] == []
    balances = {a.name: a.balance for a in await svc.get_accounts(OWNER)}
    assert balances == {"BCA": Decimal("1000000"), "BRI": Decimal("1000000"), "Kas": 0}


async def test_delete_uses_amount_from_concurrent_edit(env) -> None:
    svc, repo, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    for _ in range(20):
        tx = await svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id)
        edited = dataclasses.replace(tx, amount=Decimal("15000"))
        _, deleted = await asyncio.gather(
            repo.update_transaction_atomic(edited, {acc.id: Decimal("-5000")}, original=tx),
            repo.delete_transaction(tx.id, OWNER),
            return_exceptions=True,
        )
        assert deleted is True
        assert (await svc.get_accounts(OWNER))[0].balance == Decimal("100000")


async def test_concurrent_edits_keep_balance_equal_to_the_saved_amount(env) -> None:
    """Dua koreksi cepat ("jadi 15rb", "eh 20rb"): saldo harus cocok dengan nominal yang akhirnya tersimpan."""
    from whatsapp_platform.features.finance.service import TransactionChangedError

    svc, repo, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    spent = Decimal("0")
    for _ in range(20):
        tx = await svc.add_expense(OWNER, Decimal("10"), "kopi", account_id=acc.id)
        results = await asyncio.gather(
            svc.correct_transaction(OWNER, tx.id, Decimal("15")),
            svc.correct_transaction(OWNER, tx.id, Decimal("20")),
            return_exceptions=True,
        )
        errors = [r for r in results if isinstance(r, BaseException)]
        assert all(isinstance(e, TransactionChangedError) for e in errors), errors
        assert len(errors) < 2
        saved = await repo.get_transaction_by_id(tx.id, OWNER)
        spent += saved.amount
        assert (await svc.get_accounts(OWNER))[0].balance == Decimal("100000") - spent


async def test_edit_rejects_stale_amount_with_clear_message(env) -> None:
    from whatsapp_platform.features.finance.service import TransactionChangedError

    svc, repo, _, _ = env
    acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("100000"))
    tx = await svc.add_expense(OWNER, Decimal("10000"), "kopi", account_id=acc.id)
    await svc.correct_transaction(OWNER, tx.id, Decimal("15000"))

    repo.get_transaction_by_id = AsyncMock(return_value=tx)  # data yang dibaca sebelum edit lain selesai
    with pytest.raises(TransactionChangedError, match="baru saja berubah"):
        await svc.correct_transaction(OWNER, tx.id, Decimal("20000"))
    assert (await svc.get_accounts(OWNER))[0].balance == Decimal("85000")


async def test_reset_audits_every_row_written_concurrently(env) -> None:
    from whatsapp_platform.features.finance.service import FinanceServiceError

    svc, repo, engine, _ = env
    reset_repo = SQLAlchemyFinanceRepository(repo._session_factory)  # tanpa pg_dump agar benar-benar bersamaan
    stop = asyncio.Event()
    saved: list[str] = []

    async def keep_writing(account_id: str) -> None:
        while not stop.is_set():
            try:
                tx = await svc.add_expense(OWNER, Decimal("1"), "kopi", account_id=account_id)
            except FinanceServiceError:  # rekening sudah di-reset: pencatatan memang harus ditolak
                return
            saved.append(tx.id)

    for _ in range(8):
        stop.clear()
        acc = await svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal("1000000"))
        writers = [asyncio.create_task(keep_writing(acc.id)) for _ in range(6)]
        # Tunggu sampai penulis benar-benar berjalan; jeda tetap membuat test bergantung pada beban mesin.
        target = len(saved) + 6
        async with asyncio.timeout(30):
            while len(saved) < target:
                await asyncio.sleep(0.005)
        await reset_repo.reset_all_data(OWNER)
        stop.set()
        await asyncio.gather(*writers)

    async with engine.connect() as conn:
        audited = set(
            (
                await conn.execute(
                    text("SELECT entity_id FROM finance_audit_log WHERE action = 'reset' AND entity_type = 'transaction'")
                )
            ).scalars()
        )
        remaining = set((await conn.execute(text("SELECT id FROM finance_transactions"))).scalars())
    assert saved
    assert set(saved) - audited - remaining == set()  # terhapus tanpa jejak
    assert remaining == set()  # transaksi yatim pada rekening yang sudah dihapus


async def test_long_account_name_gets_clear_error(env) -> None:
    from whatsapp_platform.features.finance.service import FinanceServiceError

    svc, _, _, _ = env
    with pytest.raises(FinanceServiceError, match="maksimal 100 karakter"):
        await svc.create_account(OWNER, "x" * 101, AccountType.BANK)
    assert (await svc.create_account(OWNER, "x" * 100, AccountType.BANK)).name == "x" * 100


async def test_finance_command_reports_failure_when_database_is_down() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from whatsapp_platform.features.commands.context import CommandContext
    from whatsapp_platform.features.commands.handlers.finance import FinanceCommandHandler

    engine, factory = create_engine_and_session_factory("postgresql+asyncpg://bot:rahasia@127.0.0.1:1/x")
    ctx = MagicMock(spec=CommandContext)
    ctx.message = MagicMock()
    ctx.message.sender_jid = OWNER
    ctx.message.chat_jid.is_group = False
    ctx.command = MagicMock(args=["keluar", "10rb", "kopi"])
    ctx.reply = AsyncMock()
    await FinanceCommandHandler(FinanceService(SQLAlchemyFinanceRepository(factory))).handle(ctx)
    await engine.dispose()

    [answer] = [c.args[0].lower() for c in ctx.reply.call_args_list]
    assert "gagal" in answer or "kesalahan" in answer
    assert "berhasil" not in answer and "tercatat" not in answer and "rahasia" not in answer


async def test_ai_tool_does_not_leak_database_error() -> None:
    import json

    from whatsapp_platform.domain.value_objects.jid import JID
    from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor

    jid = JID.parse(OWNER)
    engine, factory = create_engine_and_session_factory("postgresql+asyncpg://bot:rahasia@127.0.0.1:1/x")
    executor = FinanceToolExecutor(FinanceService(SQLAlchemyFinanceRepository(factory)))
    raw = await executor.execute("finance_create_account", {"name": "BCA", "initial_balance": 12345}, jid, jid)
    await engine.dispose()
    data = json.loads(raw)
    assert data["status"] == "error"
    assert "gangguan" in data["message"]
    # Koneksi bisa putus setelah data tersimpan, jadi jangan menyuruh langsung mengulang (tercatat dua kali).
    assert "riwayat" in data["message"]
    assert "127.0.0.1" not in raw
