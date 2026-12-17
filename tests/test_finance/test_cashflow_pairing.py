"""Kode pemasangan authenticator Cashflow dari bot (`!cashflow`), di PostgreSQL sungguhan."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import insert, select

from whatsapp_platform.features.cashflow.pairing import (
    CashflowPairingService,
    PairingOutcome,
)
from whatsapp_platform.infrastructure.database.models import FinanceApiAuthenticatorModel, FinanceApiPairingModel
from whatsapp_platform.shared.utils.hashing import sha256_hex

OWNER = "628111@s.whatsapp.net"
OTHER = "628222@s.whatsapp.net"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 17, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(async_db_session_factory, clock: Clock) -> CashflowPairingService:
    return CashflowPairingService(async_db_session_factory, clock=clock)


async def _enroll(factory, clock: Clock, jid: str = OWNER) -> None:
    async with factory() as db, db.begin():
        await db.execute(
            insert(FinanceApiAuthenticatorModel).values(id=1, owner_jid=jid, secret="S", enrolled_at=clock())
        )


async def _pairings(factory) -> list[FinanceApiPairingModel]:
    async with factory() as db:
        return list(
            (await db.scalars(select(FinanceApiPairingModel).order_by(FinanceApiPairingModel.created_at))).all()
        )


async def _reset_requested_at(factory) -> datetime | None:
    async with factory() as db:
        return await db.scalar(select(FinanceApiAuthenticatorModel.reset_requested_at))


async def test_first_code_when_nothing_is_enrolled(service, async_db_session_factory, clock) -> None:
    reply = await service.request_code(OWNER)

    assert reply.outcome is PairingOutcome.CODE
    assert reply.code is not None and len(reply.code) == 6 and reply.code.isdigit()
    [row] = await _pairings(async_db_session_factory)
    assert row.jid == OWNER
    assert row.code_hash == sha256_hex(reply.code)
    assert row.expires_at == clock() + timedelta(minutes=10)
    assert row.used_at is None and row.cancelled_at is None


async def test_new_code_cancels_the_previous_one(service, async_db_session_factory, clock) -> None:
    await service.request_code(OWNER)
    clock.advance(minutes=1)
    await service.request_code(OWNER)

    first, second = await _pairings(async_db_session_factory)
    assert first.cancelled_at == clock()
    assert second.cancelled_at is None


async def test_enrolled_owner_gets_no_code(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)

    reply = await service.request_code(OWNER)

    assert reply.outcome is PairingOutcome.ALREADY_ENROLLED
    assert reply.code is None
    assert await _pairings(async_db_session_factory) == []


async def test_reset_gives_a_code_only_after_24_hours(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)
    requested = await service.request_reset(OWNER)
    assert requested.outcome is PairingOutcome.RESET_REQUESTED
    assert requested.available_at == clock() + timedelta(hours=24)

    clock.advance(hours=23, minutes=59)
    pending = await service.request_code(OWNER)
    assert pending.outcome is PairingOutcome.RESET_PENDING
    assert pending.available_at == requested.available_at

    clock.advance(minutes=1)
    assert (await service.request_code(OWNER)).outcome is PairingOutcome.CODE


async def test_reset_expires_after_72_hours(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)
    await service.request_reset(OWNER)

    clock.advance(hours=72)

    assert (await service.request_code(OWNER)).outcome is PairingOutcome.ALREADY_ENROLLED


async def test_repeated_reset_request_keeps_the_original_time(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)
    first = await service.request_reset(OWNER)
    clock.advance(hours=5)

    again = await service.request_reset(OWNER)

    assert again.outcome is PairingOutcome.RESET_PENDING
    assert again.available_at == first.available_at
    assert await _reset_requested_at(async_db_session_factory) == first.available_at - timedelta(hours=24)


async def test_reset_request_after_it_expired_starts_a_new_one(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)
    await service.request_reset(OWNER)
    clock.advance(hours=73)

    again = await service.request_reset(OWNER)

    assert again.outcome is PairingOutcome.RESET_REQUESTED
    assert again.available_at == clock() + timedelta(hours=24)


async def test_reset_without_an_authenticator_gives_a_code(service) -> None:
    assert (await service.request_reset(OWNER)).outcome is PairingOutcome.CODE


async def test_cancel_clears_the_request_and_unused_codes(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)
    await service.request_reset(OWNER)
    clock.advance(hours=24)
    await service.request_code(OWNER)

    reply = await service.cancel_reset(OWNER)

    assert reply.outcome is PairingOutcome.RESET_CANCELLED
    assert await _reset_requested_at(async_db_session_factory) is None
    [row] = await _pairings(async_db_session_factory)
    assert row.cancelled_at == clock()
    assert (await service.request_code(OWNER)).outcome is PairingOutcome.ALREADY_ENROLLED


async def test_cancel_without_a_request(service, async_db_session_factory, clock) -> None:
    assert (await service.cancel_reset(OWNER)).outcome is PairingOutcome.NOTHING_TO_CANCEL
    await _enroll(async_db_session_factory, clock)
    assert (await service.cancel_reset(OWNER)).outcome is PairingOutcome.NOTHING_TO_CANCEL


async def test_sixth_code_within_an_hour_is_refused(service, async_db_session_factory, clock) -> None:
    for _ in range(5):
        assert (await service.request_code(OWNER)).outcome is PairingOutcome.CODE
        clock.advance(minutes=11)

    assert (await service.request_code(OWNER)).outcome is PairingOutcome.TOO_MANY
    assert len(await _pairings(async_db_session_factory)) == 5
    assert (await service.request_code(OTHER)).outcome is PairingOutcome.CODE

    clock.advance(minutes=5)  # kode pertama kini lebih dari satu jam lalu
    assert (await service.request_code(OWNER)).outcome is PairingOutcome.CODE


async def test_other_jid_is_treated_as_not_enrolled(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)

    reply = await service.request_code(OTHER)

    assert reply.outcome is PairingOutcome.CODE
    assert (await service.cancel_reset(OTHER)).outcome is PairingOutcome.NOTHING_TO_CANCEL


async def _pair_open(factory, jid: str = OWNER) -> str:
    """Tandai kode aktif sebagai sudah ditukar di aplikasi (seperti /v1/auth/pairing), dengan rahasia tertunda."""
    async with factory() as db, db.begin():
        row = await db.scalar(select(FinanceApiPairingModel).where(FinanceApiPairingModel.used_at.is_(None)))
        row.used_at = row.created_at
        row.pending_secret = "RAHASIA"  # noqa: S105 - rahasia khusus test
        row.enrollment_token_hash = "h-" + row.id
        row.enrollment_expires_at = row.created_at + timedelta(minutes=10)
        return row.id


async def test_cancel_voids_an_offer_already_exchanged_in_the_app(service, async_db_session_factory, clock) -> None:
    await _enroll(async_db_session_factory, clock)
    await service.request_reset(OWNER)
    clock.advance(hours=24)
    await service.request_code(OWNER)
    await _pair_open(async_db_session_factory)

    assert (await service.cancel_reset(OWNER)).outcome is PairingOutcome.RESET_CANCELLED

    [row] = await _pairings(async_db_session_factory)
    assert row.cancelled_at == clock()
    assert row.pending_secret is None


async def test_new_code_voids_an_offer_in_flight(service, async_db_session_factory, clock) -> None:
    await service.request_code(OWNER)
    await _pair_open(async_db_session_factory)

    await service.request_code(OWNER)

    first, _ = await _pairings(async_db_session_factory)
    assert first.cancelled_at == clock()
    assert first.pending_secret is None
