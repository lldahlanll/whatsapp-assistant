"""Teks WhatsApp untuk `!agent`."""

from __future__ import annotations

import re

from whatsapp_platform.domain.entities.agent_job import AgentJob, AgentJobStatus

MAX_RESULT_CHARS = 6000
_QUESTION_PREVIEW_CHARS = 60

_STATUS_LABELS = {
    AgentJobStatus.QUEUED: "antre",
    AgentJobStatus.RUNNING: "sedang dikerjakan",
    AgentJobStatus.DONE: "selesai",
    AgentJobStatus.FAILED: "gagal",
    AgentJobStatus.CANCELLED: "dibatalkan",
}


def to_whatsapp(text: str) -> str:
    """Ubah Markdown yang tidak dikenal WhatsApp (heading, **tebal**, tautan) ke bentuk yang terbaca."""
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    return re.sub(r"^#{1,6}\s+\**(.+?)\**\s*$", r"*\1*", text, flags=re.MULTILINE).strip()


def format_outcome(job: AgentJob) -> str:
    if job.status == AgentJobStatus.DONE:
        body = to_whatsapp(job.result or "")
        if len(body) > MAX_RESULT_CHARS:
            body = body[:MAX_RESULT_CHARS].rstrip() + "\n\n_(dipotong karena terlalu panjang)_"
        return f"*Riset #{job.short_id} selesai*\n\n{body}"
    return f"*Riset #{job.short_id} gagal*\n\n{job.error or 'Terjadi kesalahan.'}"


def stored_outcome(job: AgentJob) -> str:
    """Pengganti isi hasil di riwayat chat. Riwayat dibaca AI yang bisa mengubah data keuangan, jadi teks dari
    halaman web tidak boleh sampai ke sana."""
    return f"[Hasil riset #{job.short_id} terkirim]"


def format_jobs(jobs: list[AgentJob]) -> str:
    if not jobs:
        return "Belum ada tugas riset."
    lines = ["*Tugas riset*"]
    for job in jobs:
        question = " ".join(job.question.split())
        if len(question) > _QUESTION_PREVIEW_CHARS:
            question = question[:_QUESTION_PREVIEW_CHARS].rstrip() + "..."
        lines.append(f"#{job.short_id} ({_STATUS_LABELS[job.status]}): {question}")
    return "\n".join(lines)
