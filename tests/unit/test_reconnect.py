"""Sambung ulang WhatsApp tidak boleh berlipat ganda.

Insiden 14 Des 2026: setiap event terputus memulai loop baru, dan setiap percobaan membuat klien
WhatsApp baru untuk sesi yang sama. Klien-klien itu saling memutus sampai ribuan kali.
"""

from __future__ import annotations

import asyncio
import threading
from unittest.mock import MagicMock

import pytest
from neonize.events import LoggedOutEv  # type: ignore[import-untyped]

from whatsapp_platform.domain.entities.session import WhatsAppSession
from whatsapp_platform.domain.events.session_events import SessionDisconnected
from whatsapp_platform.features.session.reconnect import ExponentialBackoffReconnector
from whatsapp_platform.infrastructure.neonize.gateway import NeonizeGateway


class BlockingClient:
    """Meniru NewClient: connect() memblokir sampai stop(), seperti panggilan Go aslinya."""

    def __init__(self) -> None:
        self.handlers: dict[type, object] = {}
        self.running = 0
        self.max_running = 0
        self.starts = 0
        self.stops = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def event(self, event_type: type):
        def register(fn):
            self.handlers[event_type] = fn
            return fn

        return register

    def connect(self) -> None:
        with self._lock:
            self._stop.clear()
            self.starts += 1
            self.running += 1
            self.max_running = max(self.max_running, self.running)
        self._stop.wait(10)
        with self._lock:
            self.running -= 1

    def disconnect(self) -> None:
        """Go hanya menutup soket; connect() tetap memblokir."""

    def stop(self) -> None:
        self.stops += 1
        self._stop.set()


@pytest.fixture
def client():
    fake = BlockingClient()
    yield fake
    fake.stop()


async def _until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


class Repo:
    def __init__(self) -> None:
        self.session = WhatsAppSession(id="s")

    async def get_by_id(self, session_id: str) -> WhatsAppSession:
        return self.session

    async def save(self, session: WhatsAppSession) -> None:
        self.session = session


class FakeGateway:
    def __init__(self, connects_after: int | None = None) -> None:
        self.calls = 0
        self.connected = False
        self._after = connects_after

    async def connect(self) -> None:
        self.calls += 1
        if self._after is not None and self.calls >= self._after:
            self.connected = True

    async def is_connected(self) -> bool:
        return self.connected


def _reconnector(gateway, **kwargs) -> tuple[ExponentialBackoffReconnector, Repo]:
    repo = Repo()
    options = {"base_delay": 0.01, "max_delay": 0.02, "max_attempts": 5} | kwargs
    return ExponentialBackoffReconnector(gateway, repo, **options), repo  # type: ignore[arg-type]


# ── Gateway ─────────────────────────────────────────────────────────────────


async def test_connect_does_not_start_second_client_while_first_is_alive(client) -> None:
    gateway = NeonizeGateway(session_name="s", client=client)  # type: ignore[arg-type]
    await gateway.connect()
    await _until(lambda: client.running == 1)
    started_at = gateway._startup_time

    for _ in range(5):
        await gateway.connect()
    await asyncio.sleep(0.05)

    assert client.starts == 1
    # Pesan yang masuk selama koneksi putus tidak boleh dianggap pesan lama lalu dilewati.
    assert gateway._startup_time == started_at


async def test_connect_starts_again_after_client_ended(client) -> None:
    gateway = NeonizeGateway(session_name="s", client=client)  # type: ignore[arg-type]
    await gateway.connect()
    await _until(lambda: client.running == 1)
    client.stop()  # mis. gagal dial: panggilan Go selesai
    await _until(lambda: not gateway._client_thread.is_alive())

    await gateway.connect()
    await _until(lambda: client.starts == 2)
    assert client.max_running == 1


@pytest.mark.parametrize("cause", ["logout", "disconnect"])
async def test_connect_replaces_client_after_logout_or_disconnect(client, cause) -> None:
    gateway = NeonizeGateway(session_name="s", client=client)  # type: ignore[arg-type]
    await gateway.connect()
    await _until(lambda: client.running == 1)
    if cause == "logout":
        client.handlers[LoggedOutEv](client, MagicMock())  # type: ignore[operator]
    else:
        await gateway.disconnect()

    await gateway.connect()
    await _until(lambda: client.starts == 2)
    assert client.stops == 1
    assert client.max_running == 1  # klien lama berhenti dulu, baru yang baru dimulai


async def test_concurrent_connects_start_one_client(client) -> None:
    gateway = NeonizeGateway(session_name="s", client=client)  # type: ignore[arg-type]
    await gateway.connect()
    await _until(lambda: client.running == 1)
    await gateway.disconnect()

    await asyncio.gather(*(gateway.connect() for _ in range(5)))
    await _until(lambda: client.starts >= 2)
    await asyncio.sleep(0.05)
    assert client.starts == 2
    assert client.max_running == 1


# ── Reconnector ─────────────────────────────────────────────────────────────


async def test_many_disconnect_events_run_one_reconnect_loop() -> None:
    gateway = FakeGateway()
    reconnector, _ = _reconnector(gateway)
    await asyncio.gather(
        *(reconnector.on_disconnected(SessionDisconnected(session_id="s")) for _ in range(50))
    )
    assert gateway.calls == 5  # max_attempts, bukan 50 x 5


async def test_reconnect_works_again_after_previous_loop_finished() -> None:
    gateway = FakeGateway()
    reconnector, _ = _reconnector(gateway)
    await reconnector.on_disconnected(SessionDisconnected(session_id="s"))
    gateway._after = gateway.calls + 1
    await reconnector.on_disconnected(SessionDisconnected(session_id="s"))
    assert gateway.connected


async def test_does_nothing_when_client_reconnected_by_itself() -> None:
    gateway = FakeGateway()
    reconnector, repo = _reconnector(gateway, base_delay=0.05, max_delay=0.05)
    task = asyncio.create_task(reconnector.on_disconnected(SessionDisconnected(session_id="s")))
    await asyncio.sleep(0.01)
    gateway.connected = True
    await task
    assert gateway.calls == 0
    assert repo.session.is_active


async def test_logout_during_reconnect_repairs_and_ends_the_loop() -> None:
    gateway = FakeGateway()
    reconnector, _ = _reconnector(gateway, base_delay=0.05, max_delay=0.05)
    loop = asyncio.create_task(reconnector.on_disconnected(SessionDisconnected(session_id="s")))
    await asyncio.sleep(0.01)
    await reconnector.on_disconnected(SessionDisconnected(session_id="s", reason="loggedout"))
    assert gateway.calls == 1  # pairing ulang langsung, tidak menunggu loop
    await loop
    assert gateway.calls == 1  # loop lama berhenti, tidak mengganggu QR yang sedang tampil
