"""API diuji lewat akun finance_reader sungguhan; data dibuat bot lewat FinanceService."""

import asyncio
import hashlib
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tests.pg import reader_url, setup_finance_reader
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.finance_api.app import create_app
from whatsapp_platform.finance_api.settings import FinanceApiSettings
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository

OWNER = "628111@s.whatsapp.net"
OTHER = "628222@s.whatsapp.net"
TOKEN = "t0ken-rahasia-untuk-test"  # noqa: S105
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_settings(database_url: str) -> FinanceApiSettings:
    return FinanceApiSettings(
        database_url=database_url, token_sha256=hashlib.sha256(TOKEN.encode()).hexdigest(), owner_jid=OWNER
    )


@pytest.fixture
def api_db_url(pg_url: str, tmp_path: Path) -> str:
    result = setup_finance_reader(pg_url, tmp_path)
    assert result.returncode == 0, result.stderr
    return reader_url(pg_url)


@pytest.fixture
def svc(async_db_session_factory) -> FinanceService:
    return FinanceService(SQLAlchemyFinanceRepository(async_db_session_factory))


@pytest_asyncio.fixture
async def make_client() -> AsyncIterator[Callable[[str], AsyncClient]]:
    opened = []

    def _make(url: str) -> AsyncClient:
        app = create_app(make_settings(url))
        # raise_app_exceptions: galat yang lolos dari aplikasi akan dicatat uvicorn lengkap dengan isinya.
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://api", headers=AUTH)
        opened.append((app, client))
        return client

    yield _make
    for app, client in opened:
        await client.aclose()
        await app.state.engine.dispose()


@pytest.fixture
def client(make_client, api_db_url: str) -> AsyncClient:
    return make_client(api_db_url)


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
