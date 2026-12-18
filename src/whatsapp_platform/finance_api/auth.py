"""Login aplikasi Cashflow seperti aplikasi bank: satu HP terikat, sesi pendek, penguncian login.

Lihat docs/superpowers/specs/2026-12-17-finance-api-login-design.md. Token hanya disimpan sebagai
SHA-256. Akun finance_reader hanya-baca secara bawaan; transaksi di sini membuka mode tulis sendiri,
dan hak akses database hanya mengizinkan tulisan ke tiga tabel finance_api_*.
"""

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

from whatsapp_platform.features.cashflow.pairing import RESET_DELAY, reset_matured
from whatsapp_platform.finance_api.totp import decode_secret, matching_step, new_secret, provisioning_uri
from whatsapp_platform.infrastructure.database.models import (
    FinanceApiAuthenticatorModel,
    FinanceApiDeviceModel,
    FinanceApiLoginStateModel,
    FinanceApiPairingModel,
    FinanceApiSessionModel,
)
from whatsapp_platform.shared.utils.hashing import sha256_hex

logger = structlog.get_logger()

IDLE_TIMEOUT = timedelta(minutes=5)
SESSION_MAX = timedelta(minutes=30)
DEVICE_UNUSED_LIMIT = timedelta(days=90)
MAX_FAILED_LOGINS = 5
LOCK_DURATION = timedelta(minutes=15)
MAX_LOCK_DURATION = timedelta(hours=24)
ENROLLMENT_TTL = timedelta(minutes=10)
DEFAULT_REGION = "ID"
_STATE_ID = 1
_AUTHENTICATOR_ID = 1
# Dipakai saat authenticator belum terpasang, hanya supaya pemeriksaan kode memakan waktu yang sama.
_UNUSED_KEY = secrets.token_bytes(20)


class InvalidCredentialsError(Exception):
    """Nomor atau kode salah (sengaja tidak dibedakan)."""


class LoginLockedError(Exception):
    def __init__(self, retry_after: timedelta) -> None:
        super().__init__()
        self.retry_after_seconds = max(1, int(retry_after.total_seconds() + 0.999))


class EnrollmentExpiredError(Exception):
    """Token pemasangan tidak dikenal, kedaluwarsa, atau sudah dipakai: minta kode baru lewat WhatsApp."""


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


@dataclass(frozen=True)
class EnrollmentOffer:
    """Rahasia authenticator baru, belum berlaku sampai kode pertamanya dikirim ke /v1/auth/enroll."""

    enrollment_token: str
    secret: str
    otpauth_uri: str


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


def _new_token() -> str:
    return secrets.token_urlsafe(32)


def _count_failure(state: FinanceApiLoginStateModel, now: datetime) -> Exception:
    """Satu percobaan salah (login atau pemasangan); setiap kelima mengunci keduanya.

    Hitungan baru kembali ke 0 setelah login atau pemasangan berhasil (atau `manage buka-kunci`), jadi setiap kunci
    berikutnya dua kali lebih lama dan menebak tidak bisa terus dengan laju tetap.
    """
    state.failed_attempts += 1
    if state.failed_attempts % MAX_FAILED_LOGINS == 0:
        duration = lock_duration(state.failed_attempts // MAX_FAILED_LOGINS)
        state.locked_until = now + duration
        return LoginLockedError(duration)
    return InvalidCredentialsError()


def _outcome(failure: Exception) -> str:
    if isinstance(failure, LoginLockedError):
        return "locked"
    if isinstance(failure, EnrollmentExpiredError):
        return "expired"
    return "invalid"


async def _writable(session: AsyncSession) -> None:
    # Harus perintah pertama transaksi; akun finance_reader hanya-baca secara bawaan.
    await session.execute(text("SET TRANSACTION READ WRITE"))


class FinanceApiAuth:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        owner_phone: str,
        owner_jid: str,
        clock: Callable[[], datetime],
    ) -> None:
        self._sessions = session_factory
        self._owner_phone = owner_phone
        self._owner_jid = owner_jid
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
                key = await self._authenticator_key(db)
                # Kode selalu diperiksa, juga saat nomornya salah atau authenticator belum terpasang, supaya
                # waktunya sama.
                step = matching_step(key or _UNUSED_KEY, code, now)
                phone_ok = secrets.compare_digest(normalize_phone(phone) or "", self._owner_phone)
                fresh = step is not None and (state.last_totp_step is None or step > state.last_totp_step)
                if phone_ok and key is not None and fresh and step is not None:
                    state.failed_attempts, state.locked_until, state.last_totp_step = 0, None, step
                    grant = await self._bind_device(db, device_name, now)
                else:
                    failure = _count_failure(state, now)
        # Kegagalan dilaporkan setelah commit, supaya hitungan percobaan tetap tersimpan.
        if failure is not None:
            logger.info("Finance API login", outcome=_outcome(failure))
            raise failure
        logger.info("Finance API login", outcome="success", device_id=grant.device_id)
        return grant

    # ── Memasang authenticator dengan kode dari bot ───────────────────────────

    async def start_enrollment(self, phone: str, pairing_code: str) -> EnrollmentOffer:
        """Kode `!cashflow` milik pemilik → rahasia authenticator baru yang masih tertunda."""
        now = self._clock()
        failure: Exception | None = None
        async with self._sessions() as db, db.begin():
            await _writable(db)
            state = await self._lock_state(db)
            if state.locked_until is not None and state.locked_until > now:
                failure = LoginLockedError(state.locked_until - now)
            else:
                pairing = await db.scalar(
                    select(FinanceApiPairingModel)
                    .where(FinanceApiPairingModel.jid == self._owner_jid)
                    .where(FinanceApiPairingModel.used_at.is_(None))
                    .where(FinanceApiPairingModel.cancelled_at.is_(None))
                    .where(FinanceApiPairingModel.expires_at > now)
                    .order_by(FinanceApiPairingModel.created_at.desc())
                    .limit(1)
                    .with_for_update()
                )
                code_ok = secrets.compare_digest(pairing.code_hash if pairing else "", sha256_hex(pairing_code))
                phone_ok = secrets.compare_digest(normalize_phone(phone) or "", self._owner_phone)
                if pairing is not None and code_ok and phone_ok:
                    secret, token = new_secret(), _new_token()
                    pairing.used_at = now
                    pairing.pending_secret = secret
                    pairing.enrollment_token_hash = sha256_hex(token)
                    pairing.enrollment_expires_at = now + ENROLLMENT_TTL
                    offer = EnrollmentOffer(token, secret, provisioning_uri(secret))
                else:
                    failure = _count_failure(state, now)
        if failure is not None:
            logger.info("Finance API enrollment", outcome=_outcome(failure))
            raise failure
        logger.info("Finance API enrollment", outcome="offered")
        return offer

    async def enroll(self, enrollment_token: str, code: str, device_name: str) -> LoginGrant:
        """Kode pertama dari authenticator baru cocok → authenticator diganti, HP ini diikat, sesi dibuka."""
        now = self._clock()
        failure: Exception | None = None
        async with self._sessions() as db, db.begin():
            await _writable(db)
            state = await self._lock_state(db)
            if state.locked_until is not None and state.locked_until > now:
                failure = LoginLockedError(state.locked_until - now)
            else:
                pairing = await db.scalar(
                    select(FinanceApiPairingModel)
                    .where(FinanceApiPairingModel.enrollment_token_hash == sha256_hex(enrollment_token))
                    .with_for_update()
                )
                if (
                    pairing is None
                    or pairing.jid != self._owner_jid
                    or pairing.cancelled_at is not None
                    or pairing.pending_secret is None
                    or pairing.enrollment_expires_at is None
                    or pairing.enrollment_expires_at <= now
                    or not await self._replacement_allowed(db, now)
                ):
                    # Token 256 bit tidak bisa ditebak, jadi tidak dihitung sebagai percobaan salah.
                    failure = EnrollmentExpiredError()
                else:
                    secret = pairing.pending_secret
                    step = matching_step(decode_secret(secret), code, now)
                    if step is None:
                        failure = _count_failure(state, now)
                    else:
                        await db.execute(
                            pg_insert(FinanceApiAuthenticatorModel)
                            .values(
                                id=_AUTHENTICATOR_ID,
                                owner_jid=self._owner_jid,
                                secret=secret,
                                enrolled_at=now,
                                reset_requested_at=None,
                            )
                            .on_conflict_do_update(
                                index_elements=["id"],
                                set_={
                                    "owner_jid": self._owner_jid,
                                    "secret": secret,
                                    "enrolled_at": now,
                                    "reset_requested_at": None,
                                },
                            )
                        )
                        pairing.pending_secret = None
                        pairing.enrollment_expires_at = now
                        # Penawaran lain yang masih hidup tidak boleh mengganti authenticator ini tanpa jeda.
                        await db.execute(
                            update(FinanceApiPairingModel)
                            .where(FinanceApiPairingModel.jid == self._owner_jid)
                            .where(FinanceApiPairingModel.id != pairing.id)
                            .where(FinanceApiPairingModel.cancelled_at.is_(None))
                            .values(cancelled_at=now, pending_secret=None)
                        )
                        state.failed_attempts, state.locked_until, state.last_totp_step = 0, None, step
                        grant = await self._bind_device(db, device_name, now)
        if failure is not None:
            logger.info("Finance API enrollment", outcome=_outcome(failure))
            raise failure
        logger.info("Finance API enrollment", outcome="enrolled", device_id=grant.device_id)
        return grant

    async def _replacement_allowed(self, db: AsyncSession, now: datetime) -> bool:
        """Belum ada authenticator pemilik, atau permintaan gantinya sudah 24 jam (dan belum 72 jam).

        Bot sudah memeriksa ini sebelum memberi kode; diperiksa lagi di sini supaya jeda 24 jam tetap berlaku
        walaupun ada kode yang lolos.
        """
        authenticator = await db.scalar(
            select(FinanceApiAuthenticatorModel).where(FinanceApiAuthenticatorModel.id == _AUTHENTICATOR_ID)
        )
        if authenticator is None or authenticator.owner_jid != self._owner_jid:
            return True
        return reset_matured(authenticator, now)

    async def _authenticator_key(self, db: AsyncSession) -> bytes | None:
        """Rahasia authenticator pemilik, atau None jika belum dipasang lewat `!cashflow`."""
        authenticator = await db.scalar(
            select(FinanceApiAuthenticatorModel).where(FinanceApiAuthenticatorModel.id == _AUTHENTICATOR_ID)
        )
        if authenticator is None or authenticator.owner_jid != self._owner_jid:
            return None
        return decode_secret(authenticator.secret)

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
                token_hash=sha256_hex(device_token),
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
                .where(FinanceApiDeviceModel.token_hash == sha256_hex(device_token))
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
                token_hash=sha256_hex(access_token),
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

    async def approve_authenticator_reset(self) -> bool:
        """Pemilik di terminal server: ganti authenticator tanpa menunggu 24 jam.

        Dicatat seolah ``!cashflow ganti`` dikirim 24 jam lalu, jadi ``!cashflow`` langsung memberi kode, kesempatannya
        berlaku 48 jam, dan ``!cashflow batal`` tetap bisa membatalkan. False jika belum ada authenticator.
        """
        now = self._clock()
        async with self._sessions() as db, db.begin():
            await _writable(db)
            updated = await db.scalar(
                update(FinanceApiAuthenticatorModel)
                .where(FinanceApiAuthenticatorModel.id == _AUTHENTICATOR_ID)
                .values(reset_requested_at=now - RESET_DELAY)
                .returning(FinanceApiAuthenticatorModel.id)
            )
        approved = updated is not None
        logger.info("Finance API authenticator reset approved", approved=approved)
        return approved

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
            .where(FinanceApiSessionModel.token_hash == sha256_hex(access_token))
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
