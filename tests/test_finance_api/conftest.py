"""API diuji lewat akun finance_reader sungguhan; data dibuat bot lewat FinanceService."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tests.pg import reader_url, run_sql, setup_finance_reader
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.finance_api.app import create_app
from whatsapp_platform.finance_api.settings import FinanceApiSettings
from whatsapp_platform.finance_api.totp import code_at, decode_secret, time_step
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository

OWNER = "628111@s.whatsapp.net"
OTHER = "628222@s.whatsapp.net"
OWNER_PHONE = "6281234567890"
TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"  # noqa: S105 - rahasia khusus test


class FakeClock:
    """Jam untuk login: kode authenticator dan batas sesi diuji tanpa menunggu."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 14, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)

    def code(self, steps: int = 0) -> str:
        """Kode authenticator yang berlaku sekarang (atau ``steps`` langkah 30 detik dari sekarang)."""
        return code_at(decode_secret(TOTP_SECRET), time_step(self.now) + steps)


def make_settings(database_url: str) -> FinanceApiSettings:
    return FinanceApiSettings(database_url=database_url, owner_jid=OWNER, owner_phone=OWNER_PHONE)


async def seed_authenticator(pg_url: str, secret: str = TOTP_SECRET, owner_jid: str = OWNER) -> None:
    """Authenticator yang sudah terpasang, seperti setelah pemasangan lewat `!cashflow`."""
    values = f"(1, '{owner_jid}', '{secret}', now())"  # nilai khusus test, bukan masukan pengguna
    await run_sql(
        pg_url,
        "INSERT INTO finance_api_authenticator (id, owner_jid, secret, enrolled_at) VALUES "  # noqa: S608
        + values
        + " ON CONFLICT (id) DO UPDATE SET owner_jid = EXCLUDED.owner_jid, secret = EXCLUDED.secret",
    )


def manage_env(monkeypatch, api_db_url: str) -> None:
    """Lingkungan untuk perintah ``manage``, seperti di container finance-api."""
    for name, value in {
        "FINANCE_API_DATABASE_URL": api_db_url,
        "FINANCE_API_OWNER_JID": OWNER,
        "FINANCE_API_OWNER_PHONE": OWNER_PHONE,
    }.items():
        monkeypatch.setenv(name, value)


async def sign_in(client: AsyncClient, clock: FakeClock) -> dict:
    """Login seperti aplikasi dan pasang token aksesnya di ``client``."""
    clock.advance(seconds=30)  # kode yang sudah dipakai ditolak, jadi pakai langkah waktu baru
    response = await client.post("/v1/auth/login", json={"phone": "081234567890", "code": clock.code()})
    assert response.status_code == 200, response.text
    body = response.json()
    client.headers["Authorization"] = f"Bearer {body['access_token']}"
    return body


@pytest.fixture
def api_db_url(pg_url: str, tmp_path: Path) -> str:
    result = setup_finance_reader(pg_url, tmp_path)
    assert result.returncode == 0, result.stderr
    asyncio.run(seed_authenticator(pg_url))
    return reader_url(pg_url)


@pytest.fixture
def svc(async_db_session_factory) -> FinanceService:
    return FinanceService(SQLAlchemyFinanceRepository(async_db_session_factory))


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


MakeClient = Callable[..., Awaitable[AsyncClient]]


@pytest_asyncio.fixture
async def make_client(clock: FakeClock) -> AsyncIterator[MakeClient]:
    """Klien API; bawaannya sudah login. ``login=False`` untuk klien tanpa token."""
    opened = []

    async def _make(url: str, login: bool = True) -> AsyncClient:
        app = create_app(make_settings(url), clock=clock)
        # raise_app_exceptions: galat yang lolos dari aplikasi akan dicatat uvicorn lengkap dengan isinya.
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://api")
        opened.append((app, client))
        if login:
            await sign_in(client, clock)
        return client

    yield _make
    for app, client in opened:
        await client.aclose()
        await app.state.engine.dispose()


@pytest_asyncio.fixture
async def client(make_client: MakeClient, api_db_url: str) -> AsyncClient:
    return await make_client(api_db_url)


class FlakyDatabase:
    """Penerus TCP ke PostgreSQL yang bisa diputus dan disambung lagi."""

    def __init__(self, host: str, port: int) -> None:
        self._target = (host, port)
        self._server: asyncio.Server | None = None
        self._writers: list[asyncio.StreamWriter] = []
        self.port = 0

    async def up(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def down(self) -> None:
        assert self._server
        self._server.close()
        for writer in self._writers:
            writer.close()
        self._writers.clear()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream_reader, upstream_writer = await asyncio.open_connection(*self._target)
        self._writers += [writer, upstream_writer]
        await asyncio.gather(self._pump(reader, upstream_writer), self._pump(upstream_reader, writer))

    @staticmethod
    async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()
