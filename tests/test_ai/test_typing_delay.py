"""Status mengetik ditahan sebentar supaya balasan AI terasa natural."""

import time
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.events.messaging_events import MessageReceived
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.domain.value_objects.message_status import MessageStatus
from whatsapp_platform.features.ai.config_store import AIChatConfigStore
from whatsapp_platform.features.ai.handler import AIMessageHandler, typing_hold_seconds
from whatsapp_platform.features.ai.rate_guard import PerChatRateGuard
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse
from whatsapp_platform.infrastructure.config.settings import Settings


def test_short_reply_waits_up_to_minimum():
    assert typing_hold_seconds(reply_chars=10, elapsed=0.3, min_seconds=1.5, max_seconds=4.0) == pytest.approx(1.2)


def test_longer_reply_types_longer():
    # 120 karakter pada 40 karakter/detik = 3 detik mengetik
    assert typing_hold_seconds(reply_chars=120, elapsed=0.5, min_seconds=1.5, max_seconds=4.0) == pytest.approx(2.5)


def test_very_long_reply_is_capped():
    assert typing_hold_seconds(reply_chars=5000, elapsed=0.5, min_seconds=1.5, max_seconds=4.0) == pytest.approx(3.5)


def test_slow_ai_adds_no_extra_wait():
    assert typing_hold_seconds(reply_chars=10, elapsed=5.0, min_seconds=1.5, max_seconds=4.0) == 0.0


@pytest.mark.asyncio
async def test_reply_is_sent_after_typing_was_shown_for_the_minimum():
    chat = "628123456789@s.whatsapp.net"
    events: list[tuple[str, float]] = []

    gateway = AsyncMock()
    gateway.send_chat_presence = AsyncMock(
        side_effect=lambda jid, composing: events.append(("on" if composing else "off", time.monotonic()))
    )
    send_msg_uc = AsyncMock()
    send_msg_uc.execute = AsyncMock(side_effect=lambda *a, **k: events.append(("send", time.monotonic())))
    ai_reply_uc = AsyncMock()
    ai_reply_uc.execute = AsyncMock(
        return_value=AIResponse(text="Halo", provider_used="x", key_index_used=0, token_usage=None, latency_ms=1.0)
    )
    config_store = AIChatConfigStore()
    await config_store.set_enabled(chat, True)
    handler = AIMessageHandler(
        ai_reply_uc=ai_reply_uc,
        send_msg_uc=send_msg_uc,
        config_store=config_store,
        rate_guard=PerChatRateGuard(max_requests=10, window_seconds=60.0),
        settings=Settings(ai_typing_min_seconds=0.3, ai_typing_max_seconds=0.3),
        gateway=gateway,
    )
    msg = Message(
        id="m1",
        chat_jid=JID.parse(chat),
        sender_jid=JID.parse("628111111111@s.whatsapp.net"),
        content=TextContent(text="Hai"),
        direction=MessageDirection.INBOUND,
        status=MessageStatus.DELIVERED,
        timestamp=datetime.now(UTC),
        is_from_me=False,
    )

    await handler.on_message_received(MessageReceived(message=msg))

    assert [name for name, _ in events] == ["on", "off", "send"]
    assert events[1][1] - events[0][1] >= 0.3
