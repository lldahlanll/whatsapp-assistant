"""Tugas riset web yang didelegasikan bot ke Hermes (`!agent`)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class AgentJobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


OPEN_STATUSES = (AgentJobStatus.QUEUED, AgentJobStatus.RUNNING)


@dataclass
class AgentJob:
    id: str
    owner_jid: str
    chat_jid: str
    question: str
    status: AgentJobStatus
    created_at: datetime
    # Nomor urut per pemilik, untuk dirujuk pengguna ("!agent batal 12").
    short_id: int = 0
    run_id: str | None = None
    result: str | None = None
    # Pesan yang aman ditampilkan ke pengguna, bukan galat mentah.
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    delivered_at: datetime | None = None
    send_failures: int = 0
