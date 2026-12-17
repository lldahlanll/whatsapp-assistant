"""Unit tests for SendMessageUseCase with mocked dependencies."""

from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.application.use_cases.send_message import SendMessageUseCase


@pytest.mark.asyncio
async def test_send_message_use_case_calls_gateway():
    mock_gateway = AsyncMock()
    mock_gateway.send_text = AsyncMock(return_value="msg-id-001")

    mock_message_repo = AsyncMock()
    mock_message_repo.save = AsyncMock()

    mock_event_bus = AsyncMock()
    mock_event_bus.publish = AsyncMock()

    use_case = SendMessageUseCase(mock_gateway, mock_message_repo, mock_event_bus)
    msg = await use_case.execute("628123456789@s.whatsapp.net", "Hello, World!")

    mock_gateway.send_text.assert_awaited_once()
    mock_message_repo.save.assert_awaited_once_with(msg)
    mock_event_bus.publish.assert_awaited_once()

    assert msg.id == "msg-id-001"
    assert msg.is_from_me is True


@pytest.mark.asyncio
async def test_stored_text_replaces_what_is_saved_and_published():
    """Kode sekali pakai dikirim ke WhatsApp, tetapi riwayat dan event hanya berisi versi tersamar."""
    gateway = AsyncMock()
    gateway.send_text = AsyncMock(return_value="msg-id-002")
    repo = AsyncMock()
    bus = AsyncMock()
    use_case = SendMessageUseCase(gateway, repo, bus)

    msg = await use_case.execute("628123456789@s.whatsapp.net", "Kode: 482 913", stored_text="Kode: ••• •••")

    assert gateway.send_text.call_args[0][1] == "Kode: 482 913"
    saved = repo.save.call_args[0][0]
    published = bus.publish.call_args[0][0].message
    for message in (msg, saved, published):
        assert message.content.text == "Kode: ••• •••"
