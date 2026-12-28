"""Pesan yang dulu salah arah: "reset hp", catat + riwayat, koreksi rekening, "hapus catatan", pengingat + catat."""

import json
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.infrastructure.ai.ai_service import AIService
from whatsapp_platform.infrastructure.ai.constants import classify_intent
from whatsapp_platform.infrastructure.ai.context_policy import ContextPolicyManager
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse, ProviderMessage, ToolCall
from whatsapp_platform.infrastructure.ai.tool_policy import select_tools
from whatsapp_platform.infrastructure.config.settings import Settings

USER = JID.parse("628123456789@s.whatsapp.net")
EXP, HIST, REMIND = "finance_add_expense", "finance_get_transactions", "reminder_create"
EDIT = {"finance_get_transaction_detail", "finance_update_transaction", "finance_delete_transaction"}


def _names(text: str) -> set[str]:
    return {t.name for t in select_tools("finance", text) or []}


# ── Router ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("text", ["bayar reset hp 100rb pake bca", "bayar jasa reset laptop pake kas"])
def test_paying_for_a_reset_is_an_expense(text: str) -> None:
    assert EXP in _names(text)
    assert "finance_reset_data" not in _names(text)


@pytest.mark.parametrize("text", ["reset data keuangan", "reset semua transaksi", "hapus semua data keuanganku"])
def test_real_reset_request_keeps_the_reset_tool(text: str) -> None:
    assert "finance_reset_data" in _names(text)


@pytest.mark.parametrize(
    "text", ["beli kopi 20rb pake gopay terus tampilkan riwayat", "catat transaksi kopi 20rb pake bca"]
)
def test_recording_with_a_history_word_gets_the_record_tool(text: str) -> None:
    assert {EXP, HIST} <= _names(text)


@pytest.mark.parametrize("text", ["riwayat transaksi", "cek riwayat beli kopi 20rb", "tampilkan transaksi terakhir"])
def test_plain_history_request_only_reads(text: str) -> None:
    assert EXP not in _names(text)


@pytest.mark.parametrize(
    "text",
    [
        "bensin kemarin ternyata pake bca bukan kas",
        "kopi tadi harusnya dari gopay",
        "hapus catatan makan siang kemarin",
        "hapus transaksi parkir dari kas",
        "hapus catatan beli sepatu bekas",
    ],
)
def test_changing_a_transaction_gets_the_edit_tools(text: str) -> None:
    assert classify_intent(text) == "finance"
    assert _names(text) >= EDIT
    assert "finance_delete_account" not in _names(text)


@pytest.mark.parametrize("text", ["hapus rekening gopay", "hapus dompet kas"])
def test_deleting_an_account_still_works(text: str) -> None:
    assert "finance_delete_account" in _names(text)


@pytest.mark.parametrize(
    "text", ["ternyata acaranya pake baju merah", "harusnya kita berangkat dari rumah jam 7", "hapus foto kemarin"]
)
def test_unrelated_messages_stay_chat(text: str) -> None:
    assert classify_intent(text) == "chat"


def _policy(text: str) -> set[str]:
    settings = Settings(_env_file=None)
    policy = ContextPolicyManager.get_policy(classify_intent(text), text, settings, reminders_enabled=True)
    return {t.name for t in policy.tools or []}


@pytest.mark.parametrize(
    "text",
    [
        "ingetin bayar air besok jam 9, catat juga makan 50rb dari kas",
        "catat makan 50rb dari kas, terus ingetin bayar air besok jam 9",
        "ingetin aku rapat jam 3 dan catat parkir lima ribu pake kas",
    ],
)
def test_reminder_with_a_record_request_gets_both_tools(text: str) -> None:
    assert {EXP, REMIND} <= _policy(text)


@pytest.mark.parametrize(
    "text", ["ingetin bayar listrik 350rb besok", "ingetin catat pengeluaran 50rb nanti malam", "ingetin rapat jam 3"]
)
def test_reminder_about_money_does_not_record(text: str) -> None:
    names = _policy(text)
    assert REMIND in names
    assert EXP not in names


# ── Loop tool ────────────────────────────────────────────────────────────────


def _response(text: str = "", *calls: ToolCall) -> AIResponse:
    return AIResponse(
        text=text, provider_used="t", key_index_used=0, token_usage=None, latency_ms=0, tool_calls=list(calls) or None
    )


KOPI = ToolCall(id="k", name=EXP, arguments={"description": "kopi", "amount": 20_000})
RIWAYAT = ToolCall(id="r", name=HIST, arguments={})
INGAT = ToolCall(id="i", name=REMIND, arguments={"message": "bayar air"})


async def _run(text: str, *responses: AIResponse) -> tuple[str, list[str]]:
    service = AIService.__new__(AIService)
    service._call_provider_with_retry = AsyncMock(side_effect=responses)  # type: ignore[method-assign]
    ran: list[str] = []

    async def execute(tool_name: str, arguments: dict, **_kw) -> str:
        ran.append(tool_name)
        if tool_name == HIST:
            row = {"date": "2026-12-28", "type": "expense", "amount": 20_000, "description": "kopi", "account": "GoPay"}
            return json.dumps({"status": "success", "count": 1, "transactions": [row]})
        return json.dumps({"status": "success", "account_name": "GoPay", **arguments})

    executor = AsyncMock()
    executor.execute = AsyncMock(side_effect=execute)
    settings = Settings(_env_file=None)
    policy = ContextPolicyManager.get_policy(classify_intent(text), text, settings, reminders_enabled=True)
    result = await service.generate_reply_with_tools(
        chat_jid=str(USER), messages=[ProviderMessage(role="user", content=text)], tool_executor=executor,
        tools=policy.tools, user_jid=USER, wa_chat_jid=USER, user_text=text, intent=policy.intent,
    )
    return result.text, ran


@pytest.mark.parametrize(
    "steps",
    [(_response("", KOPI), _response("", RIWAYAT)), (_response("", KOPI, RIWAYAT),)],
    ids=["satu-satu", "sekaligus"],
)
async def test_record_then_history_shows_both(steps: tuple[AIResponse, ...]) -> None:
    text, ran = await _run("beli kopi 20rb pake gopay terus tampilkan riwayat", *steps)
    assert ran == [EXP, HIST]
    assert "Pengeluaran Dicatat" in text
    assert "RIWAYAT TRANSAKSI" in text


@pytest.mark.parametrize("order", [(KOPI, INGAT), (INGAT, KOPI)], ids=["catat-dulu", "ingat-dulu"])
async def test_reminder_and_expense_are_both_done(order: tuple[ToolCall, ...]) -> None:
    done = "Pengingat dibuat, dan kopi Rp 20.000 dicatat."
    text, ran = await _run(
        "ingetin bayar air besok jam 9, catat juga kopi 20rb", *(_response("", c) for c in order), _response(done)
    )
    assert sorted(ran) == sorted([EXP, REMIND])
    assert text == done
