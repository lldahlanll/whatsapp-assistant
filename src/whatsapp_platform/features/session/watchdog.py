"""ConnectionWatchdog — restart proses jika WhatsApp terlalu lama terputus.

Reconnect bawaan (Whatsmeow + ``ExponentialBackoffReconnector``) bisa menyerah atau macet,
sementara prosesnya tetap hidup. Akibatnya Docker (``restart: unless-stopped``) atau systemd
tidak pernah me-restart bot, dan bot diam tanpa ada yang tahu. Watchdog ini memeriksa status
koneksi secara berkala; jika terputus lebih lama dari batas waktu, ia memanggil ``on_dead``
(di ``Application``: shutdown lalu keluar dengan kode 1 agar supervisor me-restart proses).

Saat menunggu pairing (QR ditampilkan, logout dari HP, atau alur kode pairing) watchdog tidak
menghitung: pairing butuh tindakan manusia, dan restart hanya akan mengganti QR/kode yang
sedang dipakai.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

import structlog

from whatsapp_platform.application.interfaces.event_bus import IEventBus
from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
from whatsapp_platform.domain.events.session_events import QRCodeGenerated, SessionDisconnected

logger = structlog.get_logger()

_LOGOUT_REASON = "loggedout"


class ConnectionWatchdog:
    def __init__(
        self,
        gateway: IMessagingGateway,
        on_dead: Callable[[float], Awaitable[None]],
        timeout_seconds: float,
        check_interval_seconds: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
        awaiting_pairing: bool = False,
    ) -> None:
        self._gateway = gateway
        self._on_dead = on_dead
        self._timeout = timeout_seconds
        self._interval = check_interval_seconds
        self._clock = clock
        self._awaiting_pairing = awaiting_pairing
        self._down_since: float | None = None
        self._fired = False
        self._task: asyncio.Task[None] | None = None

    @property
    def enabled(self) -> bool:
        return self._timeout > 0

    def subscribe(self, event_bus: IEventBus) -> None:
        """Pantau event pairing agar menunggu scan QR / pairing ulang tidak dianggap mati."""
        event_bus.subscribe(QRCodeGenerated, self._on_qr_generated)
        event_bus.subscribe(SessionDisconnected, self._on_disconnected)

    async def _on_qr_generated(self, event: QRCodeGenerated) -> None:
        self._awaiting_pairing = True

    async def _on_disconnected(self, event: SessionDisconnected) -> None:
        if event.reason == _LOGOUT_REASON:
            self._awaiting_pairing = True

    async def _is_connected(self) -> bool:
        try:
            return await self._gateway.is_connected()
        except Exception as exc:  # gateway rusak = tidak terhubung
            logger.warning("Watchdog failed to read WhatsApp connection state", error=str(exc))
            return False

    async def check(self) -> bool:
        """Satu pemeriksaan. True jika ``on_dead`` dipanggil pada pemeriksaan ini."""
        if not self.enabled or self._fired:
            return False

        if await self._is_connected():
            if self._down_since is not None:
                logger.info(
                    "WhatsApp connection restored",
                    down_seconds=round(self._clock() - self._down_since, 1),
                )
            self._down_since = None
            self._awaiting_pairing = False
            return False

        if self._awaiting_pairing:
            self._down_since = None
            return False

        now = self._clock()
        if self._down_since is None:
            self._down_since = now
            return False

        down_seconds = now - self._down_since
        if down_seconds < self._timeout:
            return False

        self._fired = True
        logger.critical(
            "WhatsApp disconnected too long — requesting process restart",
            down_seconds=round(down_seconds, 1),
            timeout_seconds=self._timeout,
        )
        await self._on_dead(down_seconds)
        return True

    async def _run(self) -> None:
        while not self._fired:
            try:
                await self.check()
            except Exception as exc:  # watchdog tidak boleh ikut mati
                logger.error("Connection watchdog check failed", error=str(exc), exc_info=True)
            await asyncio.sleep(self._interval)

    def start(self) -> None:
        if not self.enabled:
            logger.info("Connection watchdog disabled (SESSION_WATCHDOG_TIMEOUT_SECONDS=0)")
            return
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="connection-watchdog")
            logger.info(
                "Connection watchdog started",
                timeout_seconds=self._timeout,
                check_interval_seconds=self._interval,
            )

    async def stop(self) -> None:
        if self._task is None:
            return
        if self._task is not asyncio.current_task():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
