"""Status mengetik diperbarui berkala dan selalu dimatikan."""

import asyncio

import pytest

from whatsapp_platform.application.services.typing_indicator import TypingIndicator
from whatsapp_platform.domain.value_objects.jid import JID

CHAT = JID(user="628111", server="s.whatsapp.net")


class FakeGateway:
    def __init__(self, delay: float = 0.0, error: Exception | None = None) -> None:
        self.delay = delay
        self.error = error
        self.finished: list[bool] = []

    async def send_chat_presence(self, to: JID, composing: bool) -> None:
        assert to == CHAT
        await asyncio.sleep(self.delay)
        self.finished.append(composing)
        if self.error:
            raise self.error


async def test_typing_is_refreshed_until_the_work_is_done() -> None:
    gateway = FakeGateway()
    async with TypingIndicator(gateway, CHAT, refresh_seconds=0.02):
        await asyncio.sleep(0.15)
    assert gateway.finished.count(True) >= 3
    assert gateway.finished[-1] is False
    sent = len(gateway.finished)
    await asyncio.sleep(0.06)
    assert len(gateway.finished) == sent


async def test_typing_stops_when_the_work_fails() -> None:
    gateway = FakeGateway()
    with pytest.raises(RuntimeError, match="gagal"):
        async with TypingIndicator(gateway, CHAT):
            raise RuntimeError("gagal")
    assert gateway.finished == [True, False]


async def test_off_is_sent_after_a_refresh_still_in_flight() -> None:
    gateway = FakeGateway(delay=0.05)
    async with TypingIndicator(gateway, CHAT, refresh_seconds=0.01):
        await asyncio.sleep(0.03)  # sinyal ulang sedang dikirim
    assert gateway.finished == [True, True, False]


async def test_presence_errors_do_not_break_the_work() -> None:
    gateway = FakeGateway(error=RuntimeError("putus"))
    async with TypingIndicator(gateway, CHAT, refresh_seconds=0.01):
        await asyncio.sleep(0.05)
    assert gateway.finished.count(True) >= 2
    assert gateway.finished[-1] is False


async def test_without_gateway_nothing_happens() -> None:
    async with TypingIndicator(None, CHAT):
        pass
