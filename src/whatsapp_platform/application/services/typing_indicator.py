"""Status "sedang mengetik..." yang bertahan selama sebuah pekerjaan berjalan."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from types import TracebackType

import structlog

from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
from whatsapp_platform.domain.value_objects.jid import JID

logger = structlog.get_logger()

# HP penerima menghapus status mengetik sendiri setelah beberapa puluh detik, dan setiap ada pesan masuk dari bot.
REFRESH_SECONDS = 10.0


class TypingIndicator:
    """Context manager: menyalakan status mengetik, memperbaruinya berkala, lalu mematikannya."""

    def __init__(
        self, gateway: IMessagingGateway | None, chat_jid: JID, refresh_seconds: float = REFRESH_SECONDS
    ) -> None:
        self._gateway = gateway
        self._chat_jid = chat_jid
        self._refresh_seconds = refresh_seconds
        self._done = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> None:
        await self._set(composing=True)
        self._task = asyncio.create_task(self._refresh(), name="typing-indicator")

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        # Ditunggu, bukan dibatalkan: sinyal yang sedang dikirim di thread lain bisa tiba setelah sinyal berhenti.
        self._done.set()
        if self._task:
            await self._task
        await self._set(composing=False)

    async def _refresh(self) -> None:
        while not self._done.is_set():
            with suppress(TimeoutError):
                await asyncio.wait_for(self._done.wait(), timeout=self._refresh_seconds)
                return
            await self._set(composing=True)

    async def _set(self, composing: bool) -> None:
        if self._gateway is None:
            return
        try:
            await self._gateway.send_chat_presence(self._chat_jid, composing=composing)
        except Exception as exc:  # noqa: BLE001 — status mengetik hanya hiasan
            logger.warning("Failed to send chat presence", chat=str(self._chat_jid), error=str(exc))
