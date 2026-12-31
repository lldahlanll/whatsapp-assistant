"""Loop background yang menjalankan tugas `!agent`, terpisah dari pemroses pesan supaya chat tidak macet."""

from __future__ import annotations

import asyncio
from contextlib import suppress

import structlog

from whatsapp_platform.features.agent.service import POLL_RETRY, AgentService

logger = structlog.get_logger()


class AgentWorker:
    def __init__(self, service: AgentService) -> None:
        self._service = service
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="agent-worker")
            logger.info("Agent worker started")

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
        self._task = None
        await self._service.stop_typing()

    async def _loop(self) -> None:
        wake = self._service.wake
        try:
            await self._service.warm_up()
        except Exception as exc:
            logger.error("Agent warm-up failed", error=str(exc), exc_info=True)
        while True:
            wake.clear()
            try:
                delay = await self._service.step()
            except Exception as exc:
                logger.error("Agent worker step failed", error=str(exc), exc_info=True)
                delay = POLL_RETRY
            with suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=delay)
