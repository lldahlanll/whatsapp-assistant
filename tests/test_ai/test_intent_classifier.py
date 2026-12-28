"""Classifier LLM kecil untuk pesan di "zona abu-abu" router kata kunci.

Router kata kunci tetap jalur utama (0 token). Classifier hanya dipanggil bila router
ragu: pesan "chat" yang tampak menyangkut uang, atau pesan "finance" yang tidak cocok
dengan sub-tool mana pun (sebelumnya mengirim ke-21 tool finance sekaligus).
"""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.infrastructure.ai.constants import AI_FINANCE_SYSTEM_PROMPT
from whatsapp_platform.infrastructure.ai.intent_classifier import (
    IntentDecision,
    LLMIntentClassifier,
    needs_llm_classification,
)
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse, AllProvidersExhaustedError
from whatsapp_platform.infrastructure.finance.tool_schema import FINANCE_TOOLS


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        # Router bilang chat, tapi ada nominal/angka: kemungkinan transaksi
        ("tadi abis 20rb buat makan", "chat"),
        ("kemarin keluar 150 ribu", "chat"),
        # Router bilang chat, tapi bertanya soal sisa/jumlah
        ("duit di gopay sisa berapa ya", "finance"),
        ("sisa berapa ya punyaku", "chat"),
        # Router bilang finance, tapi tidak ada sub-tool yang cocok
        ("uang kuliah adikku mahal ya", "finance"),
    ],
)
def test_ambiguous_messages_need_classification(text: str, intent: str) -> None:
    assert needs_llm_classification(text, intent) is True


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("", "chat"),
        ("halo", "simple_chat"),
        ("cuaca hari ini gimana?", "chat"),
        ("kamu bisa bantu apa aja", "chat"),
        # Slang nominal sengaja tidak didukung (keputusan pemilik bot): fokus bahasa Indonesia
        ("parkir goceng pake kas", "chat"),
        # Finance dengan sub-tool yang jelas: router sudah cukup
        ("saldo BCA berapa", "finance"),
        ("catat pengeluaran 50rb buat makan", "finance"),
        # Pengingat & memori punya jalurnya sendiri
        ("ingetin aku jam 7 minum obat", "chat"),
        ("ingat ya panggil aku Budi, umurku 25", "chat"),
        # Intent non-teks tidak diklasifikasi ulang
        ("berapa harga barang di foto ini", "image"),
    ],
)
def test_clear_messages_skip_classification(text: str, intent: str) -> None:
    assert needs_llm_classification(text, intent) is False


# ── LLMIntentClassifier ──────────────────────────────────────────────────────


def _service_replying(text: str) -> AsyncMock:
    service = AsyncMock()
    service.generate_reply = AsyncMock(
        return_value=AIResponse(
            text=text, provider_used="ninerouter", key_index_used=0, token_usage=None, latency_ms=1.0
        )
    )
    return service


async def test_classifier_returns_finance_with_requested_tools() -> None:
    service = _service_replying('{"intent": "finance", "tools": ["finance_add_expense", "finance_get_accounts"]}')

    decision = await LLMIntentClassifier(service).classify("628@s.whatsapp.net", "tadi abis 20rb buat makan")

    assert decision == IntentDecision(intent="finance", tool_names=["finance_add_expense", "finance_get_accounts"])


async def test_classifier_sends_the_user_text_and_tool_names_only() -> None:
    service = _service_replying('{"intent": "chat", "tools": []}')

    await LLMIntentClassifier(service).classify("628@s.whatsapp.net", "tadi abis 20rb buat makan")

    kwargs = service.generate_reply.call_args.kwargs
    system, user = kwargs["messages"]
    assert system.role == "system" and user.role == "user"
    assert user.content == "tadi abis 20rb buat makan"
    assert "finance_add_expense" in system.content
    # Hanya nama tool, bukan skema lengkap: prompt tetap kecil
    assert "parameters" not in system.content
    assert len(system.content) < 2000
    assert kwargs["intent"] == "intent_classifier"


async def test_classifier_drops_unknown_tool_names() -> None:
    service = _service_replying(
        '{"intent": "finance", "tools": ["finance_get_balance", "mikrotik_get_health", "rm -rf"]}'
    )

    decision = await LLMIntentClassifier(service).classify("628@s.whatsapp.net", "duit aku sisa berapa")

    assert decision == IntentDecision(intent="finance", tool_names=["finance_get_balance"])


async def test_classifier_accepts_json_in_code_fence() -> None:
    service = _service_replying('```json\n{"intent": "chat", "tools": []}\n```')

    decision = await LLMIntentClassifier(service).classify("628@s.whatsapp.net", "sisa berapa hari lagi lebaran")

    assert decision == IntentDecision(intent="chat", tool_names=[])


@pytest.mark.parametrize(
    "reply",
    [
        "finance",  # bukan JSON
        '{"intent": "network", "tools": []}',  # intent tidak dikenal
        '{"tools": ["finance_get_balance"]}',  # tanpa intent
        '{"intent": "finance", "tools": ["mikrotik_get_health"]}',  # finance tanpa tool valid
    ],
)
async def test_classifier_returns_none_on_unusable_reply(reply: str) -> None:
    decision = await LLMIntentClassifier(_service_replying(reply)).classify("628@s.whatsapp.net", "abis 20rb")

    assert decision is None


async def test_classifier_returns_none_when_provider_fails() -> None:
    service = AsyncMock()
    service.generate_reply = AsyncMock(side_effect=AllProvidersExhaustedError("down"))

    assert await LLMIntentClassifier(service).classify("628@s.whatsapp.net", "abis 20rb") is None


async def test_classifier_returns_none_on_timeout() -> None:
    async def slow_reply(**_kwargs):
        await asyncio.sleep(1)

    service = AsyncMock()
    service.generate_reply = slow_reply

    classifier = LLMIntentClassifier(service, timeout_seconds=0.01)

    assert await classifier.classify("628@s.whatsapp.net", "abis 20rb") is None


# ── Integrasi dengan AIReplyUseCase ─────────────────────────────────────────


class _FakeClassifier:
    def __init__(self, decision: IntentDecision | None) -> None:
        self.decision = decision
        self.calls: list[str] = []

    async def classify(self, chat_jid: str, text: str) -> IntentDecision | None:
        self.calls.append(text)
        return self.decision


def _reply(text: str) -> AIResponse:
    return AIResponse(text=text, provider_used="ninerouter", key_index_used=0, token_usage=None, latency_ms=1.0)


def _use_case(classifier: _FakeClassifier, tools_enabled: bool = True) -> tuple[AIReplyUseCase, AsyncMock]:
    ai_service = AsyncMock()
    ai_service.generate_reply = AsyncMock(return_value=_reply("chat"))
    ai_service.generate_reply_with_tools = AsyncMock(return_value=_reply("tools"))
    ai_service.append_to_context = AsyncMock()
    executor = AsyncMock()
    executor.is_enabled = tools_enabled
    get_conv = AsyncMock()
    get_conv.execute = AsyncMock(return_value=[])
    use_case = AIReplyUseCase(
        ai_service=ai_service,
        get_conv_uc=get_conv,
        tool_executor=executor,
        intent_classifier=classifier,
    )
    return use_case, ai_service


def _msg(text: str) -> Message:
    return Message(
        id="m1",
        chat_jid=JID.parse("628123456789@s.whatsapp.net"),
        sender_jid=JID.parse("628123456789@s.whatsapp.net"),
        content=TextContent(text=text),
        direction=MessageDirection.INBOUND,
        timestamp=datetime.now(UTC),
        push_name="Alice",
    )


async def test_gray_chat_message_routed_to_finance_with_chosen_tools() -> None:
    classifier = _FakeClassifier(IntentDecision(intent="finance", tool_names=["finance_add_expense"]))
    use_case, ai_service = _use_case(classifier)

    await use_case.execute("628123456789@s.whatsapp.net", _msg("tadi abis 20rb buat makan"))

    assert classifier.calls == ["tadi abis 20rb buat makan"]
    ai_service.generate_reply.assert_not_called()
    kwargs = ai_service.generate_reply_with_tools.call_args.kwargs
    assert kwargs["intent"] == "finance"
    assert [t.name for t in kwargs["tools"]] == ["finance_add_expense"]
    assert kwargs["messages"][0].content.startswith(AI_FINANCE_SYSTEM_PROMPT)


async def test_ambiguous_finance_message_sends_only_chosen_tools() -> None:
    classifier = _FakeClassifier(IntentDecision(intent="finance", tool_names=["finance_get_balance"]))
    use_case, ai_service = _use_case(classifier)

    await use_case.execute("628123456789@s.whatsapp.net", _msg("duit di gopay sisa berapa ya"))

    kwargs = ai_service.generate_reply_with_tools.call_args.kwargs
    assert [t.name for t in kwargs["tools"]] == ["finance_get_balance"]


async def test_finance_keyword_message_judged_chat_gets_no_tools() -> None:
    use_case, ai_service = _use_case(_FakeClassifier(IntentDecision(intent="chat", tool_names=[])))

    await use_case.execute("628123456789@s.whatsapp.net", _msg("uang kuliah adikku mahal ya"))

    ai_service.generate_reply_with_tools.assert_not_called()
    assert ai_service.generate_reply.call_args.kwargs["intent"] == "chat"


async def test_classifier_failure_keeps_keyword_routing() -> None:
    use_case, ai_service = _use_case(_FakeClassifier(None))

    await use_case.execute("628123456789@s.whatsapp.net", _msg("uang kuliah adikku mahal ya"))

    kwargs = ai_service.generate_reply_with_tools.call_args.kwargs
    assert kwargs["intent"] == "finance"
    assert len(kwargs["tools"]) == len(FINANCE_TOOLS)


@pytest.mark.parametrize("text", ["halo", "cuaca hari ini gimana?", "catat pengeluaran 50rb buat makan"])
async def test_clear_messages_do_not_call_classifier(text: str) -> None:
    classifier = _FakeClassifier(IntentDecision(intent="chat", tool_names=[]))
    use_case, _ = _use_case(classifier)

    await use_case.execute("628123456789@s.whatsapp.net", _msg(text))

    assert classifier.calls == []


async def test_classifier_skipped_when_tools_disabled() -> None:
    classifier = _FakeClassifier(IntentDecision(intent="finance", tool_names=["finance_add_expense"]))
    use_case, ai_service = _use_case(classifier, tools_enabled=False)

    await use_case.execute("628123456789@s.whatsapp.net", _msg("tadi abis 20rb buat makan"))

    assert classifier.calls == []
    ai_service.generate_reply_with_tools.assert_not_called()
