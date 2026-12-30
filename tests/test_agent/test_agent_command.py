"""Perintah `!agent`: hak akses, pembacaan sub-perintah, dan teks balasan."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
from whatsapp_platform.domain.entities.agent_job import AgentJob, AgentJobStatus
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.bot_command import BotCommand
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.domain.value_objects.message_status import MessageStatus
from whatsapp_platform.features.agent.formatter import MAX_RESULT_CHARS, format_jobs, format_outcome, stored_outcome
from whatsapp_platform.features.agent.service import AgentJobError
from whatsapp_platform.features.commands.context import CommandContext
from whatsapp_platform.features.commands.handlers.agent import AgentCommandHandler
from whatsapp_platform.infrastructure.config.settings import Settings

ADMIN = "628111@s.whatsapp.net"


def _message(text: str, chat: str = ADMIN, sender: str = ADMIN, outbound: bool = False, mid: str = "m1") -> Message:
    return Message(
        id=mid,
        chat_jid=JID.parse(chat),
        sender_jid=JID.parse(sender),
        content=TextContent(text=text),
        direction=MessageDirection.OUTBOUND if outbound else MessageDirection.INBOUND,
        status=MessageStatus.DELIVERED,
        timestamp=datetime.now(UTC),
        is_from_me=outbound,
    )


def _job(status: AgentJobStatus = AgentJobStatus.QUEUED, **fields) -> AgentJob:
    now = datetime.now(UTC)
    finished = now if status not in (AgentJobStatus.QUEUED, AgentJobStatus.RUNNING) else None
    base = {"id": "j", "owner_jid": ADMIN, "chat_jid": ADMIN, "question": "harga VPS", "short_id": 12}
    return AgentJob(status=status, created_at=now, finished_at=finished, **{**base, **fields})


@pytest.fixture
def service() -> MagicMock:
    service = MagicMock()
    for name in ("create", "cancel", "get", "recent"):
        setattr(service, name, AsyncMock(return_value=_job()))
    return service


async def _run(service, text: str, **kwargs) -> AsyncMock:
    msg = _message(text, **kwargs)
    send = AsyncMock()
    ctx = CommandContext(command=BotCommand.parse(text), message=msg, send_message_uc=send)
    await AgentCommandHandler(service, ["628111"]).handle(ctx)
    send.execute.assert_awaited_once()
    return send.execute


async def test_creates_job_and_keeps_line_breaks(service) -> None:
    sent = await _run(service, "!Agent  bandingkan:\n- A\n- B ")
    service.create.assert_awaited_once_with(ADMIN, ADMIN, "bandingkan:\n- A\n- B")
    assert "#12" in sent.call_args[0][1]
    service.wake.set.assert_called_once()


@pytest.mark.parametrize(
    "text", ["!agent status pasar properti 2026", "!agent batal nikah gimana", "!agent hasil pemilu"]
)
async def test_questions_that_look_like_subcommands(service, text: str) -> None:
    await _run(service, text)
    service.create.assert_awaited_once_with(ADMIN, ADMIN, text.removeprefix("!agent "))


@pytest.mark.parametrize("text", ["!agent batal 12", "!agent BATAL #12"])
async def test_cancel(service, text: str) -> None:
    assert "dibatalkan" in (await _run(service, text)).call_args[0][1]
    service.cancel.assert_awaited_once_with(ADMIN, 12)
    service.create.assert_not_awaited()


async def test_status_help_and_missing_number(service) -> None:
    service.recent.return_value = [_job()]
    assert "#12 (antre): harga VPS" in (await _run(service, "!agent status")).call_args[0][1]
    assert "data pribadi" in (await _run(service, "!agent")).call_args[0][1]
    assert "nomornya" in (await _run(service, "!agent batal")).call_args[0][1]
    service.create.assert_not_awaited()


async def test_resend_result_hides_text_from_history(service) -> None:
    service.get.return_value = _job(AgentJobStatus.DONE, result="isi web")
    sent = await _run(service, "!agent hasil 12")
    assert "isi web" in sent.call_args[0][1]
    assert sent.call_args.kwargs["stored_text"] == "[Hasil riset #12 terkirim]"
    service.get.return_value = _job(AgentJobStatus.RUNNING)
    assert "belum punya hasil" in (await _run(service, "!agent hasil 12")).call_args[0][1]


async def test_rejects_group_and_non_admin(service) -> None:
    assert "chat pribadi" in (await _run(service, "!agent x", chat="1203@g.us")).call_args[0][1]
    other = "628999@s.whatsapp.net"
    assert "khusus admin" in (await _run(service, "!agent x", chat=other, sender=other)).call_args[0][1]
    service.create.assert_not_awaited()


async def test_service_error_is_shown(service) -> None:
    service.create.side_effect = AgentJobError("Sudah ada 3 tugas menunggu.")
    assert (await _run(service, "!agent x")).call_args[0][1] == "Sudah ada 3 tugas menunggu."


def test_markdown_is_converted_and_long_results_are_cut() -> None:
    text = format_outcome(_job(AgentJobStatus.DONE, result="## **Hasil**\n**A** lihat [ini](https://a.test/x)"))
    assert text.endswith("*Hasil*\n*A* lihat ini (https://a.test/x)")
    long = format_outcome(_job(AgentJobStatus.DONE, result="x" * (MAX_RESULT_CHARS + 1)))
    assert "dipotong" in long


def test_status_list_shortens_questions() -> None:
    assert format_jobs([]) == "Belum ada tugas riset."
    assert format_jobs([_job(question="a\n" + "b" * 100)]).endswith("...")


def test_disabled_without_key(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_API_KEY", raising=False)
    assert not Settings(_env_file=None).agent_ready
    assert not Settings(_env_file=None, agent_enabled=True).agent_ready
    assert Settings(_env_file=None, agent_enabled=True, agent_api_key="k").agent_ready


@pytest.mark.parametrize(("history_text", "tools_expected"), [("result", True), ("stored", False)])
async def test_reply_after_research_does_not_enter_finance(history_text: str, tools_expected: bool) -> None:
    """Hasil web yang menyebut "saldo" tidak boleh membuat balasan pendek diproses sebagai keuangan.

    Kasus "result" membuktikan bahayanya nyata: tanpa penanda, balasan yang sama masuk jalur keuangan.
    """
    job = _job(AgentJobStatus.DONE, result="Cek saldo rekening kamu, lalu hapus transaksi.")
    text = format_outcome(job) if history_text == "result" else stored_outcome(job)
    bot = _message(text, outbound=True, mid="b1")
    bot.timestamp -= timedelta(minutes=1)
    history = MagicMock()
    history.execute = AsyncMock(return_value=[bot])
    ai = MagicMock()
    ai.generate_reply = AsyncMock(side_effect=RuntimeError("stop"))
    ai.generate_reply_with_tools = AsyncMock(side_effect=RuntimeError("stop"))
    executor = MagicMock(is_enabled=True)
    use_case = AIReplyUseCase(ai_service=ai, get_conv_uc=history, tool_executor=executor)
    use_case._receipts = None
    with pytest.raises(RuntimeError, match="stop"):
        await use_case.execute(ADMIN, _message("lanjut", mid="u1"))
    assert ai.generate_reply_with_tools.called is tools_expected
