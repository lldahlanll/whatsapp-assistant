"""Kode pemasangan authenticator Cashflow yang dikirim bot lewat `!cashflow`.

Bot membuat kode untuk JID pengirim; finance-api hanya menerima kode milik pemiliknya. Ganti authenticator yang
sudah terpasang ditunda 24 jam supaya pemilik sempat membatalkan. Lihat
docs/superpowers/specs/2026-12-17-finance-api-authenticator-setup-design.md.
"""

import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import structlog
from sqlalchemy import func, insert, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from whatsapp_platform.infrastructure.database.models import FinanceApiAuthenticatorModel, FinanceApiPairingModel
from whatsapp_platform.shared.utils.hashing import sha256_hex

logger = structlog.get_logger()

CODE_TTL = timedelta(minutes=10)
MAX_CODES_PER_HOUR = 5
RESET_DELAY = timedelta(hours=24)
RESET_WINDOW = timedelta(hours=72)
_AUTHENTICATOR_ID = 1


class PairingOutcome(StrEnum):
    CODE = "code"
    ALREADY_ENROLLED = "already_enrolled"
    RESET_REQUESTED = "reset_requested"
    RESET_PENDING = "reset_pending"
    RESET_CANCELLED = "reset_cancelled"
    NOTHING_TO_CANCEL = "nothing_to_cancel"
    TOO_MANY = "too_many"


@dataclass(frozen=True)
class PairingReply:
    outcome: PairingOutcome
    code: str | None = None
    available_at: datetime | None = None


def reset_matured(authenticator: FinanceApiAuthenticatorModel, now: datetime) -> bool:
    """Authenticator ini boleh diganti sekarang: permintaan ganti 24 sampai 72 jam lalu."""
    requested = _active_reset(authenticator, now)
    return requested is not None and now >= requested + RESET_DELAY


def _active_reset(authenticator: FinanceApiAuthenticatorModel | None, now: datetime) -> datetime | None:
    """Waktu permintaan ganti yang masih berlaku (kurang dari 72 jam), atau None."""
    requested = authenticator.reset_requested_at if authenticator else None
    if requested is None or now >= requested + RESET_WINDOW:
        return None
    return requested


class CashflowPairingService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sessions = session_factory
        self._clock = clock

    async def request_code(self, jid: str) -> PairingReply:
        async with self._sessions() as db, db.begin():
            now = self._clock()
            reply = await self._code_or_wait(db, jid, await self._authenticator_of(db, jid), now)
        return self._logged(reply)

    async def request_reset(self, jid: str) -> PairingReply:
        async with self._sessions() as db, db.begin():
            now = self._clock()
            authenticator = await self._authenticator_of(db, jid)
            if authenticator is None or _active_reset(authenticator, now) is not None:
                reply = await self._code_or_wait(db, jid, authenticator, now)
            else:
                authenticator.reset_requested_at = now
                reply = PairingReply(PairingOutcome.RESET_REQUESTED, available_at=now + RESET_DELAY)
        return self._logged(reply)

    async def cancel_reset(self, jid: str) -> PairingReply:
        async with self._sessions() as db, db.begin():
            now = self._clock()
            authenticator = await self._authenticator_of(db, jid)
            if authenticator is None or _active_reset(authenticator, now) is None:
                reply = PairingReply(PairingOutcome.NOTHING_TO_CANCEL)
            else:
                authenticator.reset_requested_at = None
                await self._cancel_open(db, jid, now)
                reply = PairingReply(PairingOutcome.RESET_CANCELLED)
        return self._logged(reply)

    # ── Bantuan ───────────────────────────────────────────────────────────────

    @staticmethod
    async def _authenticator_of(db: AsyncSession, jid: str) -> FinanceApiAuthenticatorModel | None:
        """Authenticator yang terpasang untuk ``jid``. Pengirim lain selalu dianggap belum memasang."""
        # Satu permintaan per JID pada satu waktu, supaya batas per jam tidak bisa dilewati bersamaan.
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:jid))"), {"jid": jid})
        authenticator = await db.scalar(
            select(FinanceApiAuthenticatorModel)
            .where(FinanceApiAuthenticatorModel.id == _AUTHENTICATOR_ID)
            .with_for_update()
        )
        if authenticator is None or authenticator.owner_jid != jid:
            return None
        return authenticator

    async def _code_or_wait(
        self, db: AsyncSession, jid: str, authenticator: FinanceApiAuthenticatorModel | None, now: datetime
    ) -> PairingReply:
        if authenticator is not None:
            requested = _active_reset(authenticator, now)
            if requested is None:
                return PairingReply(PairingOutcome.ALREADY_ENROLLED)
            if now < requested + RESET_DELAY:
                return PairingReply(PairingOutcome.RESET_PENDING, available_at=requested + RESET_DELAY)
        return await self._issue(db, jid, now)

    async def _issue(self, db: AsyncSession, jid: str, now: datetime) -> PairingReply:
        recent = await db.scalar(
            select(func.count())
            .select_from(FinanceApiPairingModel)
            .where(FinanceApiPairingModel.jid == jid)
            .where(FinanceApiPairingModel.created_at > now - timedelta(hours=1))
        )
        if (recent or 0) >= MAX_CODES_PER_HOUR:
            return PairingReply(PairingOutcome.TOO_MANY)
        await self._cancel_open(db, jid, now)
        code = f"{secrets.randbelow(10**6):06d}"
        await db.execute(
            insert(FinanceApiPairingModel).values(
                id=str(uuid.uuid4()),
                jid=jid,
                code_hash=sha256_hex(code),
                created_at=now,
                expires_at=now + CODE_TTL,
            )
        )
        return PairingReply(PairingOutcome.CODE, code=code)

    @staticmethod
    async def _cancel_open(db: AsyncSession, jid: str, now: datetime) -> None:
        """Batalkan kode yang belum dipakai dan penawaran yang sudah ditukar di aplikasi tetapi belum dipasang."""
        await db.execute(
            update(FinanceApiPairingModel)
            .where(FinanceApiPairingModel.jid == jid)
            .where(FinanceApiPairingModel.cancelled_at.is_(None))
            .where(or_(FinanceApiPairingModel.used_at.is_(None), FinanceApiPairingModel.pending_secret.is_not(None)))
            .values(cancelled_at=now, pending_secret=None)
        )

    @staticmethod
    def _logged(reply: PairingReply) -> PairingReply:
        # Tanpa JID dan kode: JID memuat nomor pengirim.
        logger.info("Cashflow pairing", outcome=reply.outcome.value)
        return reply
