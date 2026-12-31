"""Siklus hidup tugas `!agent` dengan PostgreSQL sungguhan dan Hermes tiruan."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest

from whatsapp_platform.domain.entities.agent_job import AgentJobStatus
from whatsapp_platform.features.agent.service import (
    MAX_QUEUED_JOBS,
    MAX_SEND_FAILURES,
    POLL_IDLE,
    POLL_RETRY,
    POLL_RUNNING,
    AgentJobError,
    AgentService,
)
from whatsapp_platform.features.agent.worker import AgentWorker
from whatsapp_platform.infrastructure.agent.hermes_client import (
    HermesBusyError,
    HermesError,
    HermesRun,
    HermesRunLostError,
    HermesUnavailableError,
)
from whatsapp_platform.infrastructure.database.repositories.agent_job_repo import SQLAlchemyAgentJobRepository

OWNER = "628111@s.whatsapp.net"
OTHER = "628222@s.whatsapp.net"


class FakeHermes:
    def __init__(self) -> None:
        self.toolsets = {"web"}
        self.toolset_checks = 0
        self.instance: str | None = "1:100"
        self.starts: list[tuple[str, str, str]] = []
        self.stopped: list[str] = []
        self.run = HermesRun("running")
        self.error: HermesError | None = None
        self.on_start = None

    def _check(self) -> None:
        if self.error:
            raise self.error

    async def instance_id(self) -> str | None:
        self._check()
        return self.instance

    async def enabled_toolsets(self) -> set[str]:
        self._check()
        self.toolset_checks += 1
        return self.toolsets

    async def start_run(self, key: str, question: str, instructions: str) -> str:
        self._check()
        self.starts.append((key, question, instructions))
        if self.on_start:
            await self.on_start()
        return f"run-{key}"

    async def get_run(self, run_id: str) -> HermesRun:
        self._check()
        return self.run

    async def stop_run(self, run_id: str) -> None:
        self.stopped.append(run_id)
        self._check()


class World:
    def __init__(self, session_factory) -> None:
        self.now = datetime(2026, 12, 30, 16, 30, tzinfo=UTC)  # 23:30 WIB
        self.hermes = FakeHermes()
        self.sent: list[tuple[str, str, str]] = []
        self.connected = True
        self.events: list[str] = []  # urutan status mengetik dan pengiriman
        self.send_error: Exception | None = None
        self.repo = SQLAlchemyAgentJobRepository(session_factory)
        self.service = self.new_service()

    def new_service(self) -> AgentService:
        async def send(chat: str, text: str, stored: str) -> None:
            if self.send_error:
                raise self.send_error
            self.sent.append((chat, text, stored))
            self.events.append("send")

        async def is_connected() -> bool:
            return self.connected

        @asynccontextmanager
        async def typing(chat: str):
            self.events.append(f"on {chat}")
            yield
            self.events.append("off")

        return AgentService(self.repo, self.hermes, send, is_connected, typing=typing, clock=lambda: self.now)

    async def ask(self, question: str = "harga VPS", owner: str = OWNER):
        self.now += timedelta(seconds=1)
        return await self.service.create(owner, owner, question)

    async def status(self, short_id: int = 1) -> AgentJobStatus:
        return (await self.service.get(OWNER, short_id)).status


@pytest.fixture
def world(async_db_session_factory) -> World:
    return World(async_db_session_factory)


async def test_question_to_delivered_result(world: World) -> None:
    job = await world.ask()
    assert job.short_id == 1
    assert await world.service.step() == POLL_RUNNING
    assert await world.service.step() == POLL_RUNNING
    world.hermes.run = HermesRun("completed", "Murah: A.\nSumber: https://a.test")
    assert await world.service.step() == 0.0

    assert await world.status() == AgentJobStatus.DONE
    assert world.sent == [
        (OWNER, "*Riset #1 selesai*\n\nMurah: A.\nSumber: https://a.test", "[Hasil riset #1 terkirim]")
    ]
    assert await world.service.step() == POLL_IDLE
    assert len(world.sent) == 1
    key, question, instructions = world.hermes.starts[0]
    assert (key, question) == (job.id, "harga VPS")
    assert "2026-12-30" in instructions
    assert OWNER not in instructions and "628111" not in instructions


async def test_restart_before_run_id_saved_resends_identical_request(world: World) -> None:
    await world.ask()

    async def crash() -> None:
        raise RuntimeError("bot mati")

    world.hermes.on_start = crash
    with pytest.raises(RuntimeError):
        await world.service.step()
    world.hermes.on_start = None
    world.now += timedelta(hours=1)  # sudah berganti tanggal di WIB
    world.service = world.new_service()
    await world.service.step()
    assert len(world.hermes.starts) == 2
    assert world.hermes.starts[0] == world.hermes.starts[1]


async def test_running_job_continues_after_restart(world: World) -> None:
    await world.ask()
    await world.service.step()
    world.service = world.new_service()
    world.hermes.run = HermesRun("completed", "Beres")
    await world.service.step()
    assert len(world.hermes.starts) == 1
    assert await world.status() == AgentJobStatus.DONE


async def test_jobs_run_one_at_a_time_in_order(world: World) -> None:
    await world.ask("satu")
    await world.ask("dua")
    await world.service.step()
    await world.service.step()
    assert [s[1] for s in world.hermes.starts] == ["satu"]
    world.hermes.run = HermesRun("completed", "ok")
    await world.service.step()
    await world.service.step()
    assert [s[1] for s in world.hermes.starts] == ["satu", "dua"]


async def test_queue_limit_and_question_limit(world: World) -> None:
    for _ in range(MAX_QUEUED_JOBS):
        await world.ask()
    with pytest.raises(AgentJobError, match="menunggu"):
        await world.ask()
    with pytest.raises(AgentJobError, match="1000"):
        await world.ask("x" * 1001)


async def test_numbers_are_per_owner_and_private(world: World) -> None:
    await world.ask()
    other = await world.ask(owner=OTHER)
    assert other.short_id == 1
    await world.ask()
    with pytest.raises(AgentJobError, match="#2 tidak ditemukan"):
        await world.service.get(OTHER, 2)
    assert [j.short_id for j in await world.service.recent(OTHER)] == [1]


async def test_extra_toolset_blocks_the_job(world: World) -> None:
    world.hermes.toolsets = {"web", "terminal"}
    await world.ask()
    await world.service.step()
    assert world.hermes.starts == []
    assert await world.status() == AgentJobStatus.FAILED
    assert "terminal" not in world.sent[0][1]


async def test_toolsets_are_checked_once_per_hermes_process(world: World) -> None:
    await world.service.warm_up()
    await world.ask()
    await world.service.step()
    assert world.hermes.toolset_checks == 1
    await world.service.cancel(OWNER, 1)

    world.hermes.instance, world.hermes.toolsets = "1:200", {"web", "file"}  # restart dengan pengaturan lain
    await world.ask()
    await world.service.step()
    assert await world.status(2) == AgentJobStatus.FAILED
    assert len(world.hermes.starts) == 1


async def test_unknown_hermes_process_is_always_checked(world: World) -> None:
    world.hermes.instance = None
    await world.service.warm_up()
    await world.ask()
    await world.service.step()
    assert world.hermes.toolset_checks == 2


async def test_warm_up_survives_hermes_being_down(world: World) -> None:
    world.hermes.error = HermesUnavailableError("mati")
    await world.service.warm_up()


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        (HermesRun("failed", error="Traceback rahasia"), "gagal diselesaikan"),
        (HermesRun("completed", "  "), "gagal diselesaikan"),
        (HermesRun("cancelled"), "gagal diselesaikan"),
        (HermesRun("interrupted"), "terhenti di tengah jalan"),
    ],
)
async def test_unsuccessful_runs(world: World, run: HermesRun, expected: str) -> None:
    await world.ask()
    await world.service.step()
    world.hermes.run = run
    await world.service.step()
    assert await world.status() == AgentJobStatus.FAILED
    assert expected in world.sent[0][1]
    assert "rahasia" not in world.sent[0][1]


async def test_lost_run_and_rejected_key(world: World) -> None:
    await world.ask()
    await world.service.step()
    world.hermes.error = HermesRunLostError("404")
    await world.service.step()
    assert "terhenti" in world.sent[0][1]
    world.hermes.error = HermesError("401")
    await world.ask()
    await world.service.step()
    assert "belum diatur dengan benar" in world.sent[1][1]


async def test_busy_hermes_keeps_job_queued(world: World) -> None:
    world.hermes.error = HermesBusyError("429")
    await world.ask()
    for _ in range(3):
        assert await world.service.step() == POLL_RETRY
        world.now += timedelta(minutes=5)
    assert await world.status() == AgentJobStatus.QUEUED


async def test_unreachable_hermes_recovers_or_fails_after_five_minutes(world: World) -> None:
    await world.ask()
    world.now += timedelta(hours=1)  # lama mengantre tidak ikut dihitung
    world.hermes.error = HermesUnavailableError("mati")
    assert await world.service.step() == POLL_RETRY
    world.now += timedelta(minutes=4)
    await world.service.step()
    world.hermes.error = None
    await world.service.step()
    assert await world.status() == AgentJobStatus.RUNNING

    world.hermes.error = HermesUnavailableError("mati")
    await world.service.step()
    world.now += timedelta(minutes=4)
    await world.service.step()
    assert await world.status() == AgentJobStatus.RUNNING
    world.now += timedelta(minutes=1)
    await world.service.step()
    assert "tidak bisa dihubungi" in world.sent[0][1]


async def test_timeout_stops_the_run(world: World) -> None:
    job = await world.ask()
    await world.service.step()
    world.now += timedelta(minutes=10)
    assert await world.service.step() == POLL_RUNNING
    world.now += timedelta(seconds=1)
    await world.service.step()
    assert world.hermes.stopped == [f"run-{job.id}"]
    assert "terlalu lama" in world.sent[0][1]


async def test_cancel_queued_running_and_closed(world: World) -> None:
    job = await world.ask()
    await world.ask()
    await world.service.step()
    await world.service.cancel(OWNER, 1)
    assert world.hermes.stopped == [f"run-{job.id}"]
    await world.service.cancel(OWNER, 2)
    with pytest.raises(AgentJobError, match="sudah tidak berjalan"):
        await world.service.cancel(OWNER, 1)
    world.hermes.run = HermesRun("completed", "terlambat")
    assert await world.service.step() == POLL_IDLE
    assert world.sent == []


async def test_cancel_while_request_is_being_sent(world: World) -> None:
    job = await world.ask()

    async def cancel() -> None:
        await world.service.cancel(OWNER, 1)

    world.hermes.on_start = cancel
    await world.service.step()
    assert world.hermes.stopped == [f"run-{job.id}"]
    assert await world.status() == AgentJobStatus.CANCELLED


async def test_cancel_works_when_hermes_is_down(world: World) -> None:
    await world.ask()
    await world.service.step()
    world.hermes.error = HermesUnavailableError("mati")
    await world.service.cancel(OWNER, 1)
    assert await world.status() == AgentJobStatus.CANCELLED


async def test_result_waits_for_whatsapp_and_retries(world: World) -> None:
    await world.ask()
    await world.service.step()
    world.hermes.run = HermesRun("completed", "ok")
    world.connected = False
    await world.service.step()
    assert await world.service.step() == POLL_RETRY
    assert world.sent == []
    world.connected, world.send_error = True, RuntimeError("putus")
    assert await world.service.step() == POLL_RETRY
    world.send_error = None
    await world.service.step()
    assert len(world.sent) == 1


async def test_gives_up_sending_but_result_is_kept(world: World) -> None:
    await world.ask()
    await world.service.step()
    world.hermes.run = HermesRun("completed", "ok")
    world.send_error = RuntimeError("putus")
    for _ in range(MAX_SEND_FAILURES):
        await world.service.step()
    world.send_error = None
    assert await world.service.step() == POLL_IDLE
    assert world.sent == []
    assert (await world.service.get(OWNER, 1)).result == "ok"


async def test_worker_wakes_immediately_for_new_job(world: World) -> None:
    worker = AgentWorker(world.service)
    worker.start()
    try:
        await asyncio.sleep(0.2)  # sudah tidur 30 detik
        await world.ask()
        world.service.wake.set()
        async with asyncio.timeout(3):
            while not world.hermes.starts:
                await asyncio.sleep(0.02)
    finally:
        await worker.stop()


async def test_typing_shows_while_running_and_stops_before_the_result(world: World) -> None:
    await world.ask()
    await world.service.step()  # masih antre saat putaran ini dimulai
    assert world.events == []
    await world.service.step()
    await world.service.step()
    assert world.events == [f"on {OWNER}"]
    world.hermes.run = HermesRun("completed", "ok")
    await world.service.step()
    assert world.events == [f"on {OWNER}", "off", "send"]


async def test_typing_stops_when_cancelled(world: World) -> None:
    await world.ask()
    await world.service.step()
    await world.service.step()
    await world.service.cancel(OWNER, 1)
    await world.service.step()
    assert world.events == [f"on {OWNER}", "off"]


async def test_typing_moves_to_the_next_job(world: World) -> None:
    await world.ask()
    await world.ask(owner=OTHER)
    await world.service.step()
    await world.service.step()
    await world.service.cancel(OWNER, 1)
    await world.service.step()
    await world.service.step()
    assert world.events == [f"on {OWNER}", "off", f"on {OTHER}"]


async def test_typing_stops_when_the_worker_stops(world: World) -> None:
    await world.ask()
    await world.service.step()
    await world.service.step()
    await AgentWorker(world.service).stop()
    assert world.events == [f"on {OWNER}", "off"]
