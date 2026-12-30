"""IAgentJobRepository — penyimpanan tugas riset `!agent`."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from whatsapp_platform.domain.entities.agent_job import AgentJob


class IAgentJobRepository(ABC):
    @abstractmethod
    async def create(self, job: AgentJob) -> AgentJob:
        """Simpan tugas baru; ``short_id`` diisi otomatis (nomor urut per pemilik)."""

    @abstractmethod
    async def get_by_short_id(self, owner_jid: str, short_id: int) -> AgentJob | None: ...

    @abstractmethod
    async def list_recent(self, owner_jid: str, limit: int) -> list[AgentJob]:
        """Semua tugas yang masih terbuka, lalu ``limit`` tugas selesai terbaru."""

    @abstractmethod
    async def count_queued(self) -> int: ...

    @abstractmethod
    async def get_current(self) -> AgentJob | None:
        """Tugas yang sedang berjalan; jika tidak ada, antrean paling lama."""

    @abstractmethod
    async def mark_running(self, job_id: str, run_id: str, at: datetime) -> bool:
        """``queued`` -> ``running``. False jika tugas sudah tidak antre (mis. baru dibatalkan)."""

    @abstractmethod
    async def finish(self, job: AgentJob) -> bool:
        """Simpan status akhir beserta hasilnya. False jika tugas sudah ditutup lebih dulu."""

    @abstractmethod
    async def list_undelivered(self, max_failures: int) -> list[AgentJob]:
        """Tugas selesai/gagal yang belum terkirim, paling lama dulu."""

    @abstractmethod
    async def save_delivery(self, job: AgentJob) -> None:
        """Simpan ``delivered_at`` dan ``send_failures``."""
