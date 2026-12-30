"""AgentFeature — riset web lewat Hermes (`!agent`)."""

from __future__ import annotations

import structlog

from whatsapp_platform.application.interfaces.container import IContainer
from whatsapp_platform.application.interfaces.feature_module import IFeatureModule
from whatsapp_platform.features.agent.service import AgentService
from whatsapp_platform.features.agent.worker import AgentWorker
from whatsapp_platform.infrastructure.config.settings import Settings

logger = structlog.get_logger()


class AgentFeature(IFeatureModule):
    def __init__(self) -> None:
        self._worker: AgentWorker | None = None

    @property
    def name(self) -> str:
        return "agent"

    async def initialize(self, container: IContainer) -> None:
        settings = container.resolve(Settings)
        if not settings.agent_ready:
            if settings.agent_enabled:
                logger.error("AGENT_ENABLED=true tetapi AGENT_API_KEY kosong: !agent tidak dinyalakan")
            return
        self._worker = AgentWorker(container.resolve(AgentService))
        self._worker.start()

    async def shutdown(self) -> None:
        if self._worker:
            await self._worker.stop()
