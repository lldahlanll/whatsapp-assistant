"""Login aplikasi Cashflow seperti aplikasi bank: satu HP terikat, sesi pendek, penguncian login.

Lihat docs/superpowers/specs/2026-12-17-finance-api-login-design.md. Token hanya disimpan sebagai
SHA-256. Akun finance_reader hanya-baca secara bawaan; transaksi di sini membuka mode tulis sendiri,
dan hak akses database hanya mengizinkan tulisan ke tiga tabel finance_api_*.
"""

import hashlib
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

import phonenumbers
import structlog
from sqlalchemy import insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from whatsapp_platform.finance_api.totp import matching_step
from whatsapp_platform.infrastructure.database.models import (
    FinanceApiDeviceModel,
    FinanceApiLoginStateModel,
    FinanceApiSessionModel,
)

logger = structlog.get_logger()

IDLE_TIMEOUT = timedelta(minutes=5)
SESSION_MAX = timedelta(minutes=30)
DEVICE_UNUSED_LIMIT = timedelta(days=90)
MAX_FAILED_LOGINS = 5
LOCK_DURATION = timedelta(minutes=15)
MAX_LOCK_DURATION = timedelta(hours=24)
DEFAULT_REGION = "ID"
_STATE_ID = 1


class InvalidCredentialsError(Exception):
    """Nomor atau kode salah (sengaja tidak dibedakan)."""


class LoginLockedError(Exception):
    def __init__(self, retry_after: timedelta) -> None:
        super().__init__()
        self.retry_after_seconds = max(1, int(retry_after.total_seconds() + 0.999))


class UnauthorizedError(Exception):
    """Token tidak dikenal atau HP sudah dicabut: harus login dengan nomor dan kode."""


class SessionExpiredError(Exception):
    """Token akses sah, tetapi sesinya sudah berakhir: cukup buka sesi baru lewat biometrik."""


@dataclass(frozen=True)
class SessionGrant:
    access_token: str
    expires_at: datetime
    idle_timeout: timedelta = IDLE_TIMEOUT


@dataclass(frozen=True)
class LoginGrant:
    device_id: str
    device_token: str
    session: SessionGrant


def lock_duration(lock_number: int) -> timedelta:
    """Kunci ke-1 15 menit, lalu dua kali lipat setiap kali, paling lama 24 jam."""
    return min(LOCK_DURATION * 2 ** min(lock_number - 1, 16), MAX_LOCK_DURATION)


def normalize_phone(raw: str) -> str | None:
    """``0812…``, ``+62812…``, atau ``62812…`` → ``62812…``; None jika bukan nomor."""
    candidate = raw.strip()
    if candidate.isdigit() and not candidate.startswith("0"):
        candidate = f"+{candidate}"
    try:
        number = phonenumbers.parse(candidate, DEFAULT_REGION)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_possible_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164).lstrip("+")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _new_token() -> str:
    return secrets.token_urlsafe(32)


async def _writable(session: AsyncSession) -> None:
    # Harus perintah pertama transaksi; akun finance_reader hanya-baca secara bawaan.
    await session.execute(text("SET TRANSACTION READ WRITE"))


class FinanceApiAuth:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        owner_phone: str,
        totp_key: bytes,
        clock: Callable[[], datetime],
    ) -> None:
        self._sessions = session_factory
        self._owner_phone = owner_phone
        self._totp_key = totp_key
        self._clock = clock

    # ── Login dengan nomor dan kode ───────────────────────────────────────────

    async def login(self, phone: str, code: str, device_name: str) -> LoginGrant:
        now = self._clock()
        failure: Exception | None = None
        async with self._sessions() as db, db.begin():
            await _writable(db)
            state = await self._lock_state(db)
            if state.locked_until is not None and state.locked_until > now:
                failure = LoginLockedError(state.locked_until - now)
            else:
                # Kode selalu diperiksa, juga saat nomornya salah, supaya waktunya sama.
                step = matching_step(self._totp_key, code, now)
                phone_ok = secrets.compare_digest(normalize_phone(phone) or "", self._owner_phone)
                fresh = step is not None and (state.last_totp_step is None or step > state.last_totp_step)
                if phone_ok and fresh and step is not None:
                    state.failed_attempts, state.locked_until, state.last_totp_step = 0, None, step
                    grant = await self._bind_device(db, device_name, now)
                else:
                    # Hitungan baru kembali ke 0 setelah login berhasil (atau `manage buka-kunci`), jadi
                    # setiap kunci berikutnya dua kali lebih lama dan menebak tidak bisa terus dengan laju tetap.
                    state.failed_attempts += 1
                    if state.failed_attempts % MAX_FAILED_LOGINS == 0:
                        duration = lock_duration(state.failed_attempts // MAX_FAILED_LOGINS)
                        state.locked_until = now + duration
                        failure = LoginLockedError(duration)
                    else:
                        failure = InvalidCredentialsError()
        # Kegagalan dilaporkan setelah commit, supaya hitungan percobaan tetap tersimpan.
        if failure is not None:
            logger.info("Finance API login", outcome="locked" if isinstance(failure, LoginLockedError) else "invalid")
            raise failure
        logger.info("Finance API login", outcome="success", device_id=grant.device_id)
        return grant

    async def unlock_login(self) -> bool:
        """Buka kunci login dan kembalikan hitungan gagal ke 0. True jika tadinya terkunci."""
        now = self._clock()
        async with self._sessions() as db, db.begin():
            await _writable(db)
            state = await self._lock_state(db)
            was_locked = state.locked_until is not None and state.locked_until > now
            state.failed_attempts, state.locked_until = 0, None
        logger.info("Finance API login unlocked", was_locked=was_locked)
        return was_locked

    async def _lock_state(self, db: AsyncSession) -> FinanceApiLoginStateModel:
        await db.execute(
            pg_insert(FinanceApiLoginStateModel)
            .values(id=_STATE_ID, failed_attempts=0)
            .on_conflict_do_nothing(index_elements=["id"])
        )
        # Baris dijamin ada (baru saja dibuat jika belum), jadi scalar_one.
        result = await db.execute(
            select(FinanceApiLoginStateModel).where(FinanceApiLoginStateModel.id == _STATE_ID).with_for_update()
        )
        return result.scalar_one()

    async def _bind_device(self, db: AsyncSession, device_name: str, now: datetime) -> LoginGrant:
        # Satu HP aktif: HP lain dan sesinya dicabut.
        await self._revoke_devices(db, now)
        device_id, device_token = str(uuid.uuid4()), _new_token()
        await db.execute(
            insert(FinanceApiDeviceModel).values(
                id=device_id,
                token_hash=_hash(device_token),
                name=device_name.strip()[:60],
                created_at=now,
                last_used_at=now,
            )
        )
        session = await self._start_session(db, device_id, now)
        return LoginGrant(device_id=device_id, device_token=device_token, session=session)

    # ── Sesi setelah biometrik ────────────────────────────────────────────────

    async def open_session(self, device_token: str) -> SessionGrant:
        now = self._clock()
        expired = False
        async with self._sessions() as db, db.begin():
            await _writable(db)
            device = await db.scalar(
                select(FinanceApiDeviceModel)
                .where(FinanceApiDeviceModel.token_hash == _hash(device_token))
                .where(FinanceApiDeviceModel.revoked_at.is_(None))
                .with_for_update()
            )
            if device is None:
                raise UnauthorizedError
            if device.last_used_at < now - DEVICE_UNUSED_LIMIT:
                await self._revoke_devices(db, now, device.id)
                expired = True
            else:
                device.last_used_at = now
                await self._end_sessions(db, now, device.id)
                grant = await self._start_session(db, device.id, now)
        if expired:
            raise UnauthorizedError
        return grant

    async def _start_session(self, db: AsyncSession, device_id: str, now: datetime) -> SessionGrant:
        access_token = _new_token()
        await db.execute(
            insert(FinanceApiSessionModel).values(
                id=str(uuid.uuid4()),
                device_id=device_id,
                token_hash=_hash(access_token),
                created_at=now,
                last_seen_at=now,
            )
        )
        return SessionGrant(access_token=access_token, expires_at=now + SESSION_MAX)

    async def authenticate(self, access_token: str) -> None:
        """Periksa token akses dan perpanjang batas diam. Galat jika tidak boleh lanjut."""
        now = self._clock()
        async with self._sessions() as db, db.begin():
            await _writable(db)
            row = await self._session_with_device(db, access_token)
            if row is None:
                raise UnauthorizedError
            session, device = row
            if device.revoked_at is not None:
                raise UnauthorizedError
            idle = session.last_seen_at <= now - IDLE_TIMEOUT
            too_long = session.created_at <= now - SESSION_MAX
            if session.ended_at is None and not idle and not too_long:
                session.last_seen_at = now
                return
            if session.ended_at is None:
                session.ended_at = now
        raise SessionExpiredError

    async def end_session(self, access_token: str) -> None:
        """Kunci aplikasi. Sesi yang sudah habis tetap boleh ditutup."""
        now = self._clock()
        async with self._sessions() as db, db.begin():
            await _writable(db)
            row = await self._session_with_device(db, access_token)
            if row is None or row[1].revoked_at is not None:
                raise UnauthorizedError
            if row[0].ended_at is None:
                row[0].ended_at = now

    async def revoke_device(self, access_token: str) -> None:
        """Keluar: cabut HP pemilik token ini beserta semua sesinya.

        Sesi terakhir HP itu boleh sudah habis, tetapi token dari sesi yang lebih lama ditolak, supaya
        token lama yang bocor tidak bisa mengeluarkan HP pemilik.
        """
        now = self._clock()
        async with self._sessions() as db, db.begin():
            await _writable(db)
            row = await self._session_with_device(db, access_token)
            if row is None or row[1].revoked_at is not None:
                raise UnauthorizedError
            session, device = row
            newer = await db.scalar(
                select(FinanceApiSessionModel.id)
                .where(FinanceApiSessionModel.device_id == device.id)
                .where(FinanceApiSessionModel.created_at > session.created_at)
                .limit(1)
            )
            if newer is None:
                await self._revoke_devices(db, now, device.id)
        if newer is not None:
            raise SessionExpiredError
        logger.info("Finance API device revoked", device_id=row[1].id)

    async def revoke_all(self) -> int:
        """HP hilang: cabut semua HP dan sesinya. Mengembalikan jumlah HP yang dicabut."""
        now = self._clock()
        async with self._sessions() as db, db.begin():
            await _writable(db)
            count = await self._revoke_devices(db, now)
        logger.info("Finance API all devices revoked", count=count)
        return count

    # ── Bantuan ───────────────────────────────────────────────────────────────

    @staticmethod
    async def _session_with_device(
        db: AsyncSession, access_token: str
    ) -> tuple[FinanceApiSessionModel, FinanceApiDeviceModel] | None:
        result = await db.execute(
            select(FinanceApiSessionModel, FinanceApiDeviceModel)
            .join(FinanceApiDeviceModel, FinanceApiDeviceModel.id == FinanceApiSessionModel.device_id)
            .where(FinanceApiSessionModel.token_hash == _hash(access_token))
            .with_for_update(of=FinanceApiSessionModel)
        )
        row = result.first()
        return None if row is None else (row[0], row[1])

    @staticmethod
    async def _end_sessions(db: AsyncSession, now: datetime, device_id: str | None = None) -> None:
        query = update(FinanceApiSessionModel).where(FinanceApiSessionModel.ended_at.is_(None))
        if device_id is not None:
            query = query.where(FinanceApiSessionModel.device_id == device_id)
        await db.execute(query.values(ended_at=now))

    async def _revoke_devices(self, db: AsyncSession, now: datetime, device_id: str | None = None) -> int:
        query = update(FinanceApiDeviceModel).where(FinanceApiDeviceModel.revoked_at.is_(None))
        if device_id is not None:
            query = query.where(FinanceApiDeviceModel.id == device_id)
        result = await db.execute(query.values(revoked_at=now).returning(FinanceApiDeviceModel.id))
        revoked = result.scalars().all()
        await self._end_sessions(db, now, device_id)
        return len(revoked)
