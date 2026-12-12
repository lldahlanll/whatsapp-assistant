"""Sapaan singkat (intent simple_chat) memakai system prompt ringkas, bukan prompt lengkap.

Prompt lengkap (~1.900 karakter: aturan format WhatsApp, panjang jawaban, dst.) tidak
terpakai untuk membalas "halo" atau "makasih"; prompt ringkas menghemat ~390 token per sapaan.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse

CHAT = "628123456789@s.whatsapp.net"


async def _system_prompt_for(text: str) -> str:
    ai_service = AsyncMock()
    ai_service.generate_reply = AsyncMock(
        return_value=AIResponse(
            text="Halo!", provider_used="ninerouter", key_index_used=0, token_usage=None, latency_ms=1.0
        )
    )
    ai_service.append_to_context = AsyncMock()
    get_conv = AsyncMock()
    get_conv.execute = AsyncMock(return_value=[])
    # Seperti produksi: executor finance aktif, sehingga router intent berjalan
    executor = AsyncMock()
    executor.is_enabled = True
    use_case = AIReplyUseCase(ai_service=ai_service, get_conv_uc=get_conv, tool_executor=executor)

    message = Message(
        id="m1",
        chat_jid=JID.parse(CHAT),
        sender_jid=JID.parse(CHAT),
        content=TextContent(text=text),
        direction=MessageDirection.INBOUND,
        timestamp=datetime.now(UTC),
        push_name="Alice",
    )
    await use_case.execute(CHAT, message)

    system = ai_service.generate_reply.call_args.kwargs["messages"][0]
    assert system.role == "system"
    return system.content


@pytest.mark.parametrize("text", ["halo", "makasih ya", "oke", "selamat pagi"])
async def test_greeting_uses_compact_system_prompt(text: str) -> None:
    content = await _system_prompt_for(text)

    # Termasuk catatan tanggal (~190 karakter); prompt lengkap saja sudah ~1.900 karakter.
    assert len(content) < 800
    assert "Nara" in content


async def test_role_question_prompt_still_explains_what_the_bot_does() -> None:
    content = await _system_prompt_for("kamu siapa?")

    assert len(content) < 800
    assert "keuangan" in content.lower()


async def test_regular_chat_keeps_full_system_prompt() -> None:
    content = await _system_prompt_for("cuaca hari ini gimana?")

    assert len(content) > 1500
