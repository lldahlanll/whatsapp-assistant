"""Aplikasi FastAPI untuk API keuangan: data hanya dibaca, satu pemilik, login seperti aplikasi bank."""

import asyncio
import base64
import time
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

import asyncpg  # type: ignore[import-untyped]
import structlog
from fastapi import APIRouter, Depends, FastAPI, Header, Path, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException

from whatsapp_platform.domain.entities.finance import FinanceTransaction, TransactionType
from whatsapp_platform.finance_api.auth import (
    EnrollmentExpiredError,
    FinanceApiAuth,
    InvalidCredentialsError,
    LoginLockedError,
    SessionExpiredError,
    UnauthorizedError,
)
from whatsapp_platform.finance_api.guides import GUIDES
from whatsapp_platform.finance_api.schemas import (
    AccountOption,
    Balance,
    Budget,
    Cashflow,
    CategoryOption,
    CategoryTotal,
    EnrollRequest,
    Filters,
    Guide,
    Health,
    LoginRequest,
    LoginResponse,
    PairingRequest,
    PairingResponse,
    SessionResponse,
    Summary,
    Transaction,
    TransactionPage,
    TrendMonth,
    local_time,
)
from whatsapp_platform.finance_api.settings import FinanceApiSettings
from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.infrastructure.database.types import to_utc
from whatsapp_platform.shared.utils.timezone import month_bounds_utc, now_local

logger = structlog.get_logger()

HEALTH_TIMEOUT_SECONDS = 5
RECENT_TRANSACTIONS = 10

_HTTP_ERRORS = {
    404: ("not_found", "Alamat tidak ditemukan."),
    405: ("method_not_allowed", "Metode ini tidak didukung."),
}
_UNAUTHORIZED = ("unauthorized", "Silakan masuk lagi dengan nomor dan kode authenticator.")
_SESSION_EXPIRED = ("session_expired", "Sesi berakhir. Buka kunci aplikasi lagi.")

# [0-9], bukan \d: \d juga menerima angka dari aksara lain.
Month = Annotated[str | None, Query(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")]
RowId = Annotated[str | None, Query(max_length=36)]


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


def _invalid_parameter(name: str) -> JSONResponse:
    return _error(422, "invalid_parameter", f"Parameter '{name}' tidak valid.")


class _InvalidCursorError(ValueError):
    pass


def _encode_cursor(tx: FinanceTransaction) -> str:
    position = f"{tx.transaction_date.isoformat()}|{tx.id}"
    return base64.urlsafe_b64encode(position.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True).decode()
        moment, _, row_id = raw.partition("|")
        date = datetime.fromisoformat(moment)
        if date.tzinfo is None or not row_id:
            raise _InvalidCursorError
        return to_utc(date), row_id
    except (ValueError, OverflowError) as exc:
        raise _InvalidCursorError from exc


def _database_unavailable(exc: Exception) -> bool:
    if isinstance(exc, DBAPIError):
        return exc.connection_invalidated or isinstance(exc, OperationalError | InterfaceError)
    # Galat asyncpg tanpa bungkus SQLAlchemy hanya muncul saat membuka koneksi.
    return isinstance(exc, OSError | TimeoutError | PoolTimeoutError | asyncpg.PostgresError | asyncpg.InterfaceError)


def _parse_month(month: str | None) -> tuple[int, int]:
    if month is None:
        now = now_local()
        return now.year, now.month
    return int(month[:4]), int(month[5:])


def _bearer(authorization: str) -> str:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise UnauthorizedError
    return token


def _now() -> datetime:
    return datetime.now(UTC)


def create_app(settings: FinanceApiSettings, clock: Callable[[], datetime] = _now) -> FastAPI:
    """Aplikasi siap pakai. Koneksi database baru dibuka saat pertama dipakai, jadi boleh menyala duluan."""
    engine, session_factory = create_engine_and_session_factory(settings.database_url.get_secret_value())
    repo = SQLAlchemyFinanceRepository(session_factory)
    auth = FinanceApiAuth(session_factory, settings.owner_phone, settings.owner_jid, clock)
    owner = settings.owner_jid

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False, lifespan=lifespan)
    app.state.engine = engine

    async def require_session(authorization: Annotated[str, Header()] = "") -> None:
        await auth.authenticate(_bearer(authorization))

    # ── Galat, log, dan header ────────────────────────────────────────────────

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        code, message = _HTTP_ERRORS.get(exc.status_code, ("http_error", "Permintaan tidak bisa diproses."))
        return _error(exc.status_code, code, message, dict(exc.headers or {}))

    # Dua jenis 401 menentukan langkah aplikasi: login ulang, atau cukup biometrik lagi.
    @app.exception_handler(UnauthorizedError)
    async def unauthorized(_: Request, __: UnauthorizedError) -> JSONResponse:
        return _error(401, *_UNAUTHORIZED, headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(SessionExpiredError)
    async def session_expired(_: Request, __: SessionExpiredError) -> JSONResponse:
        return _error(401, *_SESSION_EXPIRED, headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(InvalidCredentialsError)
    async def invalid_credentials(_: Request, __: InvalidCredentialsError) -> JSONResponse:
        return _error(401, "invalid_credentials", "Nomor atau kode salah.")

    @app.exception_handler(EnrollmentExpiredError)
    async def enrollment_expired(_: Request, __: EnrollmentExpiredError) -> JSONResponse:
        return _error(401, "enrollment_expired", "Pemasangan kedaluwarsa. Minta kode baru lewat WhatsApp.")

    @app.exception_handler(LoginLockedError)
    async def login_locked(_: Request, exc: LoginLockedError) -> JSONResponse:
        minutes = -(-exc.retry_after_seconds // 60)
        wait = f"{minutes} menit" if minutes < 60 else f"{-(-minutes // 60)} jam"
        return _error(
            429,
            "login_locked",
            f"Terlalu banyak percobaan. Coba lagi dalam {wait}.",
            {"Retry-After": str(exc.retry_after_seconds)},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return _invalid_parameter(str(exc.errors()[0]["loc"][-1]))

    @app.exception_handler(_InvalidCursorError)
    async def cursor_error(_: Request, __: _InvalidCursorError) -> JSONResponse:
        return _invalid_parameter("cursor")

    def failure_response(exc: Exception, path: str) -> JSONResponse:
        # Teks galat SQLAlchemy memuat parameter query (nominal, kata kunci), jadi hanya jenis dan
        # lokasinya yang dicatat.
        unavailable = _database_unavailable(exc)
        frames = traceback.extract_tb(exc.__traceback__)[-5:]
        logger.error(
            "Finance API request failed",
            path=path,
            error_type=type(exc).__name__,
            sqlstate=getattr(getattr(exc, "orig", exc), "sqlstate", None),
            database_unavailable=unavailable,
            location=[f"{f.filename}:{f.lineno} {f.name}" for f in frames],
        )
        if unavailable:
            return _error(503, "database_unavailable", "Data sedang tidak bisa dibaca. Coba lagi sebentar lagi.")
        return _error(500, "internal_error", "Terjadi kesalahan di server.")

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        started = time.monotonic()
        failure: Exception | None = None
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - galat yang lolos akan dicatat uvicorn lengkap dengan isinya
            failure = exc
        # Alamat yang tidak dikenal tidak dicatat apa adanya, karena isinya bebas diatur orang luar.
        path = getattr(request.scope.get("route"), "path", "(tidak dikenal)")
        if failure is not None:
            response = failure_response(failure, path)
        response.headers["Cache-Control"] = "no-store"
        if path != "/health" or response.status_code != 200:
            logger.info(
                "Finance API request",
                method=request.method,
                path=path,
                status=response.status_code,
                duration_ms=round((time.monotonic() - started) * 1000),
            )
        return response

    # ── Endpoint ──────────────────────────────────────────────────────────────

    @app.get("/health")
    async def health() -> Health:
        async with asyncio.timeout(HEALTH_TIMEOUT_SECONDS), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return Health(status="ok")

    login = APIRouter(prefix="/v1/auth")

    @login.post("/login")
    async def sign_in(body: LoginRequest) -> LoginResponse:
        return LoginResponse.from_login(await auth.login(body.phone, body.code, body.device_name))

    @login.post("/pairing")
    async def start_pairing(body: PairingRequest) -> PairingResponse:
        offer = await auth.start_enrollment(body.phone, body.pairing_code)
        return PairingResponse(
            enrollment_token=offer.enrollment_token, secret=offer.secret, otpauth_uri=offer.otpauth_uri
        )

    @login.post("/enroll")
    async def finish_enrollment(body: EnrollRequest) -> LoginResponse:
        return LoginResponse.from_login(await auth.enroll(body.enrollment_token, body.code, body.device_name))

    @login.post("/session")
    async def open_session(authorization: Annotated[str, Header()] = "") -> SessionResponse:
        return SessionResponse.build(await auth.open_session(_bearer(authorization)))

    @login.delete("/session", status_code=status.HTTP_204_NO_CONTENT)
    async def end_session(authorization: Annotated[str, Header()] = "") -> None:
        await auth.end_session(_bearer(authorization))

    @login.delete("/device", status_code=status.HTTP_204_NO_CONTENT)
    async def sign_out(authorization: Annotated[str, Header()] = "") -> None:
        await auth.revoke_device(_bearer(authorization))

    app.include_router(login)

    v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_session)])

    @v1.get("/summary")
    async def summary(month: Month = None) -> Summary:
        now = now_local()
        year, month_number = _parse_month(month)
        start, end = month_bounds_utc(year, month_number)
        trend = await repo.get_monthly_trend(owner, year, month_number)
        budgets = await repo.list_budgets_with_progress(
            owner, month_number, year, include_recurring=(year, month_number) == (now.year, now.month)
        )
        return Summary(
            month=f"{year}-{month_number:02d}",
            generated_at=local_time(now),
            balance=Balance.build(await repo.get_accounts(owner)),
            cashflow=Cashflow.build(trend[-1]),
            trend=[TrendMonth.build(m) for m in trend],
            categories=[CategoryTotal.build(c) for c in await repo.get_category_summary(owner, start, end)],
            income_categories=[
                CategoryTotal.build(c)
                for c in await repo.get_category_summary(owner, start, end, TransactionType.INCOME)
            ],
            budgets=[Budget.build(b) for b in budgets],
            recent_transactions=[
                Transaction.build(t) for t in await repo.find_transactions(owner, limit=RECENT_TRANSACTIONS)
            ],
        )

    @v1.get("/transactions")
    async def transactions(
        month: Month = None,
        account_id: RowId = None,
        category_id: RowId = None,
        type: TransactionType | None = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
        cursor: Annotated[str | None, Query(max_length=200)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> TransactionPage:
        filters: dict[str, Any] = {
            "account_id": account_id,
            "category_id": category_id,
            "transaction_type": type.value if type else None,
            "keyword": q.strip() if q else None,
            "before": None if cursor is None else _decode_cursor(cursor),
        }
        if month:
            filters["start"], filters["end"] = month_bounds_utc(*_parse_month(month))
        rows = await repo.find_transactions(owner, limit=limit + 1, **filters)
        page = rows[:limit]
        return TransactionPage(
            items=[Transaction.build(t) for t in page],
            next_cursor=_encode_cursor(page[-1]) if len(rows) > limit else None,
        )

    @v1.get("/filters")
    async def filters() -> Filters:
        return Filters(
            accounts=[AccountOption.build(a) for a in await repo.get_accounts(owner, include_inactive=True)],
            categories=[CategoryOption.build(c) for c in await repo.get_categories(owner)],
        )

    @v1.get("/guides/{topic}")
    async def guide(topic: Annotated[str, Path(max_length=40)]) -> Guide:
        found = GUIDES.get(topic)
        if found is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        return found

    app.include_router(v1)
    return app
