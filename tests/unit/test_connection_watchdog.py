"""ConnectionWatchdog: bot yang lama terputus dari WhatsApp harus memicu restart proses.

Tanpa watchdog, reconnect yang menyerah membuat proses tetap hidup tapi tidak terhubung,
sehingga Docker (restart: unless-stopped) tidak pernah me-restart-nya.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.mocks.mock_event_bus import MockEventBus
from tests.mocks.mock_gateway import MockMessagingGateway
from whatsapp_platform.domain.events.session_events import QRCodeGenerated, SessionDisconnected
from whatsapp_platform.features.session.watchdog import ConnectionWatchdog


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class DeadRecorder:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, down_seconds: float) -> None:
        self.calls.append(down_seconds)


def _make(
    timeout: float = 300.0, awaiting_pairing: bool = False
) -> tuple[ConnectionWatchdog, MockMessagingGateway, MockEventBus, FakeClock, DeadRecorder]:
    gateway = MockMessagingGateway()
    bus = MockEventBus()
    clock = FakeClock()
    dead = DeadRecorder()
    watchdog = ConnectionWatchdog(
        gateway,
        on_dead=dead,
        timeout_seconds=timeout,
        clock=clock,
        awaiting_pairing=awaiting_pairing,
    )
    watchdog.subscribe(bus)
    return watchdog, gateway, bus, clock, dead


@pytest.mark.asyncio
async def test_fires_when_disconnected_longer_than_timeout() -> None:
    watchdog, gateway, _, clock, dead = _make(timeout=300)
    await gateway.connect()
    assert await watchdog.check() is False

    await gateway.disconnect()
    assert await watchdog.check() is False  # timer mulai
    clock.advance(301)

    assert await watchdog.check() is True
    assert len(dead.calls) == 1
    assert dead.calls[0] >= 300


@pytest.mark.asyncio
async def test_does_not_fire_before_timeout() -> None:
    watchdog, gateway, _, clock, dead = _make(timeout=300)
    await gateway.disconnect()
    await watchdog.check()
    clock.advance(299)

    assert await watchdog.check() is False
    assert dead.calls == []


@pytest.mark.asyncio
async def test_reconnect_resets_timer() -> None:
    watchdog, gateway, _, clock, dead = _make(timeout=300)
    await watchdog.check()  # terputus sejak awal
    clock.advance(200)
    await gateway.connect()
    await watchdog.check()

    await gateway.disconnect()
    await watchdog.check()
    clock.advance(200)  # total putus kedua baru 200 detik

    assert await watchdog.check() is False
    assert dead.calls == []


@pytest.mark.asyncio
async def test_never_connected_at_startup_also_fires() -> None:
    """Sesi sudah terpasang tapi koneksi awal gagal (mis. internet mati saat boot)."""
    watchdog, _, _, clock, dead = _make(timeout=300)
    await watchdog.check()
    clock.advance(300)

    assert await watchdog.check() is True
    assert len(dead.calls) == 1


@pytest.mark.asyncio
async def test_fires_only_once() -> None:
    watchdog, _, _, clock, dead = _make(timeout=300)
    await watchdog.check()
    clock.advance(301)
    await watchdog.check()
    clock.advance(301)
    await watchdog.check()

    assert len(dead.calls) == 1


@pytest.mark.asyncio
async def test_waiting_for_qr_scan_does_not_fire() -> None:
    """Restart saat menunggu scan QR hanya akan mengganti QR yang sedang di-scan."""
    watchdog, _, bus, clock, dead = _make(timeout=300)
    await bus.publish(QRCodeGenerated(session_id="s", qr_code="qr"))
    await watchdog.check()
    clock.advance(3600)

    assert await watchdog.check() is False
    assert dead.calls == []


@pytest.mark.asyncio
async def test_remote_logout_waits_for_new_pairing() -> None:
    watchdog, gateway, bus, clock, dead = _make(timeout=300)
    await gateway.connect()
    await watchdog.check()

    await gateway.disconnect()
    await bus.publish(SessionDisconnected(session_id="s", reason="loggedout"))
    await watchdog.check()
    clock.advance(3600)

    assert await watchdog.check() is False
    assert dead.calls == []


@pytest.mark.asyncio
async def test_transient_disconnect_event_does_not_count_as_pairing() -> None:
    watchdog, gateway, bus, clock, dead = _make(timeout=300)
    await gateway.connect()
    await watchdog.check()

    await gateway.disconnect()
    await bus.publish(SessionDisconnected(session_id="s", reason="disconnected"))
    await watchdog.check()
    clock.advance(301)

    assert await watchdog.check() is True
    assert len(dead.calls) == 1


@pytest.mark.asyncio
async def test_pairing_ends_once_connected_then_normal_rule_applies() -> None:
    watchdog, gateway, bus, clock, dead = _make(timeout=300)
    await bus.publish(QRCodeGenerated(session_id="s", qr_code="qr"))
    await watchdog.check()
    clock.advance(1000)

    await gateway.connect()  # QR sudah di-scan
    await watchdog.check()
    await gateway.disconnect()
    await watchdog.check()
    clock.advance(301)

    assert await watchdog.check() is True
    assert len(dead.calls) == 1


@pytest.mark.asyncio
async def test_initial_pairing_code_flow_is_treated_as_awaiting_pairing() -> None:
    watchdog, _, _, clock, dead = _make(timeout=300, awaiting_pairing=True)
    await watchdog.check()
    clock.advance(3600)

    assert await watchdog.check() is False
    assert dead.calls == []


@pytest.mark.asyncio
async def test_timeout_zero_disables_watchdog() -> None:
    watchdog, _, _, clock, dead = _make(timeout=0)
    await watchdog.check()
    clock.advance(10_000)

    assert await watchdog.check() is False
    assert dead.calls == []


@pytest.mark.asyncio
async def test_background_loop_triggers_callback() -> None:
    gateway = MockMessagingGateway()
    fired = asyncio.Event()

    async def on_dead(_: float) -> None:
        fired.set()

    watchdog = ConnectionWatchdog(
        gateway, on_dead=on_dead, timeout_seconds=0.05, check_interval_seconds=0.01
    )
    watchdog.start()
    try:
        await asyncio.wait_for(fired.wait(), timeout=2)
    finally:
        await watchdog.stop()


@pytest.mark.asyncio
async def test_gateway_error_counts_as_disconnected() -> None:
    watchdog, gateway, _, clock, dead = _make(timeout=300)

    async def boom() -> bool:
        raise RuntimeError("client gone")

    gateway.is_connected = boom  # type: ignore[method-assign]
    await watchdog.check()
    clock.advance(301)

    assert await watchdog.check() is True
    assert len(dead.calls) == 1
