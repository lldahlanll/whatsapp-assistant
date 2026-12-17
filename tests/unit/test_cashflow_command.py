"""Perintah `!cashflow`: pesan bot untuk tiap hasil, tanpa database."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.bot_command import BotCommand
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.domain.value_objects.message_status import MessageStatus
from whatsapp_platform.features.cashflow.pairing import PairingOutcome, PairingReply
from whatsapp_platform.features.commands.context import CommandContext
from whatsapp_platform.features.commands.handlers.cashflow import CashflowCommandHandler

SENDER = "628111@s.whatsapp.net"
# 2026-12-18 01:00 UTC = 08:00 WIB
AT = datetime(2026, 12, 18, 1, 0, tzinfo=UTC)


def _ctx(text: str, chat: str = SENDER) -> CommandContext:
    msg = Message(
        id="m1",
        chat_jid=JID.parse(chat),
        sender_jid=JID.parse(SENDER),
        content=TextContent(text=text),
        direction=MessageDirection.INBOUND,
        status=MessageStatus.DELIVERED,
        timestamp=datetime.now(UTC),
    )
    send = AsyncMock()
    send.execute = AsyncMock(return_value=msg)
    return CommandContext(command=BotCommand.parse(text, prefix="!"), message=msg, send_message_uc=send)


def _reply(ctx: CommandContext) -> str:
    ctx.send_message_uc.execute.assert_awaited_once()
    return ctx.send_message_uc.execute.call_args[0][1]


@pytest.fixture
def service() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def handler(service) -> CashflowCommandHandler:
    return CashflowCommandHandler(service)


def test_name_and_description(handler) -> None:
    assert handler.command_name == "cashflow"
    assert "Cashflow" in handler.description


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (
            PairingReply(PairingOutcome.CODE, code="482913"),
            "Kode pemasangan Cashflow: 482 913\nBerlaku 10 menit. Jangan berikan ke siapa pun.",
        ),
        (
            PairingReply(PairingOutcome.ALREADY_ENROLLED),
            "Authenticator sudah terpasang. Untuk menggantinya, kirim !cashflow ganti. "
            "Penggantian baru bisa dilakukan 24 jam setelahnya.",
        ),
        (
            PairingReply(PairingOutcome.RESET_PENDING, available_at=AT),
            "Penggantian baru bisa mulai 18-12-2026 08:00. Bukan Anda? Kirim !cashflow batal.",
        ),
        (PairingReply(PairingOutcome.TOO_MANY), "Terlalu sering, coba lagi nanti."),
    ],
)
async def test_messages_for_request_code(handler, service, reply, expected) -> None:
    service.request_code.return_value = reply
    ctx = _ctx("!cashflow")

    await handler.handle(ctx)

    service.request_code.assert_awaited_once_with(SENDER)
    assert _reply(ctx) == expected
    assert ctx.send_message_uc.execute.call_args[0][0] == SENDER


async def test_code_is_never_kept_in_the_chat_history(handler, service) -> None:
    service.request_code.return_value = PairingReply(PairingOutcome.CODE, code="482913")
    ctx = _ctx("!cashflow")

    await handler.handle(ctx)

    stored = ctx.send_message_uc.execute.call_args.kwargs["stored_text"]
    assert "482" not in stored and "913" not in stored
    assert stored.startswith("Kode pemasangan Cashflow:")


async def test_ganti_requests_a_reset(handler, service) -> None:
    service.request_reset.return_value = PairingReply(PairingOutcome.RESET_REQUESTED, available_at=AT)
    ctx = _ctx("!cashflow ganti")

    await handler.handle(ctx)

    service.request_reset.assert_awaited_once_with(SENDER)
    assert _reply(ctx) == (
        "Permintaan ganti authenticator dicatat. Mulai 18-12-2026 08:00 kirim !cashflow untuk mendapat kode. "
        "Bukan Anda? Kirim !cashflow batal."
    )


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (PairingReply(PairingOutcome.RESET_CANCELLED), "Permintaan ganti authenticator dibatalkan."),
        (PairingReply(PairingOutcome.NOTHING_TO_CANCEL), "Tidak ada permintaan ganti authenticator."),
    ],
)
async def test_batal_cancels(handler, service, reply, expected) -> None:
    service.cancel_reset.return_value = reply
    ctx = _ctx("!cashflow BATAL")

    await handler.handle(ctx)

    service.cancel_reset.assert_awaited_once_with(SENDER)
    assert _reply(ctx) == expected


async def test_other_arguments_act_like_plain_cashflow(handler, service) -> None:
    service.request_code.return_value = PairingReply(PairingOutcome.TOO_MANY)
    await handler.handle(_ctx("!cashflow apa"))
    service.request_code.assert_awaited_once_with(SENDER)


async def test_groups_are_refused_without_touching_the_service(handler, service) -> None:
    ctx = _ctx("!cashflow", chat="1203630@g.us")

    await handler.handle(ctx)

    assert _reply(ctx) == "Kirim perintah ini lewat chat pribadi."
    assert service.mock_calls == []
