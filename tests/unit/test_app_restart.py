"""Watchdog meminta restart → proses benar-benar keluar dengan kode != 0.

Docker (restart: unless-stopped) / systemd (Restart=on-failure) hanya bisa memulihkan bot
jika prosesnya keluar. Thread Neonize bukan daemon, jadi keluar normal bisa menggantung:
main() harus memakai hard exit setelah shutdown (berbatas waktu).
"""

from __future__ import annotations

import asyncio

import pytest

import whatsapp_platform.app as app_module
from whatsapp_platform.app import Application
from whatsapp_platform.infrastructure.config.settings import Settings


class _ExitCalled(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _capture_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_exit(code: int) -> None:
        raise _ExitCalled(code)

    monkeypatch.setattr(app_module, "_hard_exit", fake_exit)


class _FakeApp:
    """Application palsu: start() langsung mensimulasikan watchdog yang menyerah."""

    stop_hangs = False

    def __init__(self) -> None:
        self._running = False
        self.exit_code: int | None = None
        self.stopped = False

    async def start(self) -> None:
        self._running = True
        asyncio.get_running_loop().call_later(0.05, self.request_restart, 1)

    def request_restart(self, code: int) -> None:
        self.exit_code = code

    async def stop(self) -> None:
        if self.stop_hangs:
            await asyncio.sleep(3600)
        self.stopped = True
        self._running = False


@pytest.mark.asyncio
async def test_on_whatsapp_dead_requests_restart_with_failure_code() -> None:
    app = Application(Settings(session_name="test", database_url="postgresql+asyncpg://bot@127.0.0.1:1/x"))
    assert app.exit_code is None

    await app._on_whatsapp_dead(301.0)

    assert app.exit_code == 1


@pytest.mark.asyncio
async def test_main_stops_app_and_exits_with_requested_code(monkeypatch: pytest.MonkeyPatch) -> None:
    _capture_exit(monkeypatch)
    fake = _FakeApp()
    monkeypatch.setattr(app_module, "Application", lambda: fake)

    with pytest.raises(_ExitCalled) as exc:
        await asyncio.wait_for(app_module.main(), timeout=5)

    assert exc.value.code == 1
    assert fake.stopped is True


@pytest.mark.asyncio
async def test_main_still_exits_when_shutdown_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    _capture_exit(monkeypatch)
    monkeypatch.setattr(app_module, "_RESTART_STOP_TIMEOUT_SECONDS", 0.1)
    fake = _FakeApp()
    fake.stop_hangs = True
    monkeypatch.setattr(app_module, "Application", lambda: fake)

    with pytest.raises(_ExitCalled) as exc:
        await asyncio.wait_for(app_module.main(), timeout=5)

    assert exc.value.code == 1
