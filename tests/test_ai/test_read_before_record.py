"""LLM kadang mengecek saldo dulu sebelum mencatat; giliran tidak boleh berakhir di daftar saldo."""

import json
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.infrastructure.ai.ai_service import AIService
from whatsapp_platform.infrastructure.ai.claim_guard import UNBACKED_CLAIM_REPLY, is_unbacked_finance_action_claim
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse, ProviderMessage, ToolCall
from whatsapp_platform.infrastructure.finance.tool_schema import FINANCE_TOOLS

USER = JID.parse("628123456789@s.whatsapp.net")
BALANCE = ToolCall(id="b", name="finance_get_balance", arguments={})
TWO = "beli permen seribu dari bca dan parkir dua ribu dari bca"


def _add(desc: str, amount: int) -> ToolCall:
    return ToolCall(id=desc, name="finance_add_expense", arguments={"description": desc, "amount": amount})


def _response(text: str = "", *calls: ToolCall) -> AIResponse:
    return AIResponse(
        text=text, provider_used="t", key_index_used=0, token_usage=None, latency_ms=0, tool_calls=list(calls) or None
    )


async def _run(
    text: str, *responses: AIResponse, offered: tuple[str, ...] = ("finance_add_expense",), fail: bool = False
) -> tuple[str, list[str], int]:
    service = AIService.__new__(AIService)
    service._call_provider_with_retry = AsyncMock(side_effect=responses)  # type: ignore[method-assign]
    executed: list[str] = []

    async def execute(tool_name: str, arguments: dict, **_kw) -> str:
        executed.append(tool_name)
        if tool_name == "finance_get_balance":
            return json.dumps({
                "status": "success", "total_balance": 100_000,
                "accounts": [{"name": "BCA", "balance": 100_000, "type": "bank"}],
            })
        if fail:
            return json.dumps({"status": "error", "message": "Saldo BCA tidak cukup"})
        return json.dumps({"status": "success", "account_name": "BCA", **arguments})

    executor = AsyncMock()
    executor.execute = AsyncMock(side_effect=execute)
    result = await service.generate_reply_with_tools(
        chat_jid=str(USER), messages=[ProviderMessage(role="user", content=text)], tool_executor=executor,
        tools=[t for t in FINANCE_TOOLS if t.name in {"finance_get_balance", *offered}],
        user_jid=USER, wa_chat_jid=USER, user_text=text, intent="finance",
    )
    return result.text, executed, service._call_provider_with_retry.await_count


async def test_both_transactions_are_recorded_after_a_balance_check() -> None:
    text, executed, _ = await _run(
        TWO, _response("", BALANCE), _response("", _add("permen", 1_000)), _response("", _add("parkir", 2_000))
    )
    assert executed == ["finance_get_balance", "finance_add_expense", "finance_add_expense"]
    assert text.count("Pengeluaran Dicatat") == 2


async def test_single_transaction_is_recorded_after_a_balance_check() -> None:
    text, _, _ = await _run("beli kopi 20rb pake bca", _response("", BALANCE), _response("", _add("kopi", 20_000)))
    assert "Pengeluaran Dicatat" in text


async def test_reason_is_shown_when_recording_fails_before_a_balance_check() -> None:
    text, _, _ = await _run(
        "beli hp 5jt pake bca", _response("", _add("hp", 5_000_000)), _response("", BALANCE),
        _response("Belum dicatat, saldo BCA tidak cukup."), fail=True,
    )
    assert text == "Belum dicatat, saldo BCA tidak cukup."


async def test_false_record_claim_after_a_balance_check_is_blocked() -> None:
    text, _, _ = await _run(
        "beli kopi 20rb pake bca", _response("", BALANCE), _response("Pengeluaran kopi sudah dicatat.")
    )
    assert text == UNBACKED_CLAIM_REPLY


async def test_question_whether_something_was_recorded_is_answered() -> None:
    answer = "Kopi 20rb sudah dicatat kemarin."
    text, _, _ = await _run("kopi 20rb udah dicatat belum?", _response("", BALANCE), _response(answer))
    assert text == answer


async def test_plain_balance_question_still_takes_one_llm_call() -> None:
    text, _, calls = await _run("saldo bca berapa", _response("", BALANCE))
    assert calls == 1
    assert "100.000" in text


async def test_amount_without_a_record_tool_still_takes_one_llm_call() -> None:
    _, _, calls = await _run("saldo bca masih di atas 50rb?", _response("", BALANCE), offered=())
    assert calls == 1


@pytest.mark.parametrize(
    "reply",
    [
        "Pengeluaran belum dicatat karena saldo GoPay tidak cukup.",
        "Saldo GoPay cuma Rp 467.000, jadi pengeluaran Rp 3.000.000 tidak bisa dicatat.",
        "Transaksi gagal disimpan: saldo kurang.",
    ],
)
def test_honest_refusal_is_not_replaced(reply: str) -> None:
    assert not is_unbacked_finance_action_claim("beli hp 3jt pake gopay", reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Pengeluaran Rp 3.000.000 sudah dicatat.",
        "Pengeluaran sudah dicatat, saldo tidak cukup lagi.",
        "Pengingat belum dibuat. Pengeluaran beli hp dicatat dari GoPay.",
    ],
)
def test_false_record_claims_are_still_caught(reply: str) -> None:
    assert is_unbacked_finance_action_claim("beli hp 3jt pake gopay", reply)
