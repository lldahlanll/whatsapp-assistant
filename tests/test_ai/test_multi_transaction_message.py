"""Satu pesan berisi beberapa transaksi: bot tidak boleh berhenti setelah yang pertama."""

import json
from unittest.mock import AsyncMock

from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.infrastructure.ai.ai_service import AIService
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse, ProviderMessage, ToolCall
from whatsapp_platform.infrastructure.finance.tool_schema import FINANCE_TOOLS

USER = JID.parse("628123456789@s.whatsapp.net")
TWO = "catat makan 30rb dari gopay dan parkir 5rb dari kas"


def _call(desc: str, amount: int) -> ToolCall:
    return ToolCall(id=desc, name="finance_add_expense", arguments={"description": desc, "amount": amount})


def _response(text: str = "", *calls: ToolCall) -> AIResponse:
    return AIResponse(
        text=text, provider_used="t", key_index_used=0, token_usage=None, latency_ms=0, tool_calls=list(calls) or None
    )


async def _run(text: str, *responses: AIResponse, fail: str = "") -> tuple[str, AsyncMock, AsyncMock]:
    service = AIService.__new__(AIService)
    service._call_provider_with_retry = AsyncMock(side_effect=responses)  # type: ignore[method-assign]

    async def execute(tool_name: str, arguments: dict, **_kw) -> str:
        if arguments["description"] == fail:
            return json.dumps({"status": "error", "message": "Saldo Kas tidak cukup"})
        return json.dumps({"status": "success", "account_name": "GoPay", **arguments})

    executor = AsyncMock()
    executor.execute = AsyncMock(side_effect=execute)
    result = await service.generate_reply_with_tools(
        chat_jid=str(USER), messages=[ProviderMessage(role="user", content=text)], tool_executor=executor,
        tools=[t for t in FINANCE_TOOLS if t.name == "finance_add_expense"], user_jid=USER, wa_chat_jid=USER,
        user_text=text,
    )
    return result.text, executor.execute, service._call_provider_with_retry


async def test_second_transaction_is_recorded_when_llm_calls_one_at_a_time() -> None:
    text, execute, llm = await _run(TWO, _response("", _call("makan", 30_000)), _response("", _call("parkir", 5_000)))
    assert execute.await_count == 2
    assert llm.await_count == 2  # konfirmasi dibuat lokal, tanpa panggilan LLM ketiga
    assert "Rp 30.000" in text
    assert "Rp 5.000" in text


async def test_parallel_calls_are_confirmed_locally() -> None:
    text, _, llm = await _run(TWO, _response("", _call("makan", 30_000), _call("parkir", 5_000)))
    assert llm.await_count == 1
    assert text.count("Pengeluaran Dicatat") == 2


async def test_llm_claim_about_an_unrecorded_item_is_not_passed_on() -> None:
    text, _, _ = await _run(TWO, _response("", _call("makan", 30_000)), _response("Makan dan parkir sudah dicatat."))
    assert "Rp 30.000" in text
    assert "parkir" not in text


async def test_question_about_the_second_item_is_kept() -> None:
    text, _, _ = await _run(TWO, _response("", _call("makan", 30_000)), _response("Parkirnya pakai rekening mana?"))
    assert "Rp 30.000" in text
    assert "Parkirnya pakai rekening mana?" in text


async def test_failure_of_the_second_item_is_explained() -> None:
    text, _, _ = await _run(
        TWO, _response("", _call("makan", 30_000)), _response("", _call("parkir", 5_000)),
        _response("Parkir belum dicatat, saldo Kas tidak cukup."), fail="parkir",
    )
    assert "Rp 30.000" in text
    assert "saldo Kas tidak cukup" in text


async def test_four_items_one_at_a_time_all_get_recorded() -> None:
    items = [("kopi", 20_000), ("roti", 15_000), ("parkir", 5_000), ("bensin", 50_000)]
    text, execute, _ = await _run(
        "kopi 20rb, roti 15rb, parkir 5rb, bensin 50rb", *(_response("", _call(*i)) for i in items)
    )
    assert execute.await_count == 4
    assert text.count("Pengeluaran Dicatat") == 4


async def test_single_transaction_still_takes_one_llm_call() -> None:
    text, _, llm = await _run("beli kopi 20rb", _response("", _call("kopi", 20_000)))
    assert llm.await_count == 1
    assert "Rp 20.000" in text
