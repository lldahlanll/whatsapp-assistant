"""SQLAlchemy implementation of IAgentJobRepository."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from whatsapp_platform.domain.entities.agent_job import OPEN_STATUSES, AgentJob, AgentJobStatus
from whatsapp_platform.domain.repositories.agent_job_repository import IAgentJobRepository
from whatsapp_platform.infrastructure.database.models import AgentJobModel

_CREATE_RETRIES = 3
_OPEN = [s.value for s in OPEN_STATUSES]


def _from_model(m: AgentJobModel) -> AgentJob:
    return AgentJob(
        id=m.id,
        owner_jid=m.owner_jid,
        chat_jid=m.chat_jid,
        question=m.question,
        status=AgentJobStatus(m.status),
        created_at=m.created_at,
        short_id=m.short_id,
        run_id=m.run_id,
        result=m.result,
        error=m.error,
        started_at=m.started_at,
        finished_at=m.finished_at,
        delivered_at=m.delivered_at,
        send_failures=m.send_failures,
    )


class SQLAlchemyAgentJobRepository(IAgentJobRepository):
    def __init__(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    def _session(self) -> AsyncSession:
        return self._session_factory()  # type: ignore[no-any-return]

    async def create(self, job: AgentJob) -> AgentJob:
        # short_id = max+1 per pemilik; dua pembuatan bersamaan bisa bentrok di unique constraint -> ulangi.
        for attempt in range(_CREATE_RETRIES):
            async with self._session() as session:
                current_max = await session.scalar(
                    select(func.max(AgentJobModel.short_id)).where(AgentJobModel.owner_jid == job.owner_jid)
                )
                model = AgentJobModel(
                    id=job.id,
                    owner_jid=job.owner_jid,
                    chat_jid=job.chat_jid,
                    short_id=int(current_max or 0) + 1,
                    question=job.question,
                    status=job.status.value,
                    created_at=job.created_at,
                    send_failures=0,
                )
                session.add(model)
                try:
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    if attempt == _CREATE_RETRIES - 1:
                        raise
                    continue
                await session.refresh(model)
                return _from_model(model)
        raise RuntimeError("unreachable")

    async def get_by_short_id(self, owner_jid: str, short_id: int) -> AgentJob | None:
        rows = await self._select(
            select(AgentJobModel).where(AgentJobModel.owner_jid == owner_jid, AgentJobModel.short_id == short_id)
        )
        return rows[0] if rows else None

    async def list_recent(self, owner_jid: str, limit: int) -> list[AgentJob]:
        mine = select(AgentJobModel).where(AgentJobModel.owner_jid == owner_jid)
        open_jobs = await self._select(
            mine.where(AgentJobModel.status.in_(_OPEN)).order_by(AgentJobModel.created_at)
        )
        closed = await self._select(
            mine.where(AgentJobModel.status.not_in(_OPEN)).order_by(AgentJobModel.created_at.desc()).limit(limit)
        )
        return open_jobs + closed

    async def count_queued(self) -> int:
        async with self._session() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(AgentJobModel)
                .where(AgentJobModel.status == AgentJobStatus.QUEUED.value)
            )
            return int(count or 0)

    async def get_current(self) -> AgentJob | None:
        running_first = case((AgentJobModel.status == AgentJobStatus.RUNNING.value, 0), else_=1)
        rows = await self._select(
            select(AgentJobModel)
            .where(AgentJobModel.status.in_(_OPEN))
            .order_by(running_first, AgentJobModel.created_at)
            .limit(1)
        )
        return rows[0] if rows else None

    async def mark_running(self, job_id: str, run_id: str, at: datetime) -> bool:
        return await self._update(
            update(AgentJobModel)
            .where(AgentJobModel.id == job_id, AgentJobModel.status == AgentJobStatus.QUEUED.value)
            .values(status=AgentJobStatus.RUNNING.value, run_id=run_id, started_at=at)
        )

    async def finish(self, job: AgentJob) -> bool:
        return await self._update(
            update(AgentJobModel)
            .where(AgentJobModel.id == job.id, AgentJobModel.status.in_(_OPEN))
            .values(status=job.status.value, result=job.result, error=job.error, finished_at=job.finished_at)
        )

    async def list_undelivered(self, max_failures: int) -> list[AgentJob]:
        return await self._select(
            select(AgentJobModel)
            .where(
                AgentJobModel.status.in_([AgentJobStatus.DONE.value, AgentJobStatus.FAILED.value]),
                AgentJobModel.delivered_at.is_(None),
                AgentJobModel.send_failures < max_failures,
            )
            .order_by(AgentJobModel.created_at)
        )

    async def save_delivery(self, job: AgentJob) -> None:
        await self._update(
            update(AgentJobModel)
            .where(AgentJobModel.id == job.id)
            .values(delivered_at=job.delivered_at, send_failures=job.send_failures)
        )

    async def _select(self, stmt: Any) -> list[AgentJob]:
        async with self._session() as session:
            return [_from_model(m) for m in (await session.execute(stmt)).scalars().all()]

    async def _update(self, stmt: Any) -> bool:
        async with self._session() as session:
            result = await session.execute(stmt)
            await session.commit()
            return bool(result.rowcount)  # type: ignore[attr-defined]
