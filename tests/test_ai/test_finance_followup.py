"""Jawaban pendek atas pertanyaan bot ("Yang 7rb") tetap urusan finance, dan klaim hapus palsu ditahan.

Kejadian nyata: "Yang 7rb" diputuskan classifier (yang tidak melihat percakapan) sebagai obrolan, lalu model
tanpa tool menjawab "telah dihapus" padahal transaksinya masih ada.
"""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.infrastructure.ai.claim_guard import (
    UNBACKED_DELETE_REPLY,
    UNBACKED_SAVE_REPLY,
    UNBACKED_UPDATE_REPLY,
    is_delete_claim,
    is_save_claim,
    is_update_claim,
)
from whatsapp_platform.infrastructure.ai.intent_classifier import IntentDecision, needs_llm_classification
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse
from whatsapp_platform.infrastructure.ai.tool_policy import select_tools

USER = JID.parse("628123456789@s.whatsapp.net")
ASK = "Ada tiga transaksi kopi:\n- Rp 2.000\n- Rp 7.000\n\nTransaksi mana yang ingin dihapus?"
FAKE = "Transaksi *kopi* sebesar *Rp 7.000* pada 2026\u201112\u201127 telah dihapus."


def _msg(text: str, outbound: bool = False, age: timedelta = timedelta(0), msg_id: str = "") -> Message:
    return Message(
        id=msg_id or text[:20], chat_jid=USER, sender_jid=USER, content=TextContent(text=text),
        direction=MessageDirection.OUTBOUND if outbound else MessageDirection.INBOUND,
        timestamp=datetime.now(UTC) - age, push_name="Alice",
    )


def _use_case(history: list[Message], reply: str = "ok", ran: tuple[str, ...] = ()):
    """history: terbaru dulu, seperti dari database. ran: tool yang sukses dijalankan LLM."""
    ai = AsyncMock()
    resp = AIResponse(text=reply, provider_used="x", key_index_used=0, token_usage=None, latency_ms=1.0)

    async def with_tools(**kwargs):
        for name in ran:
            await kwargs["tool_executor"].execute(tool_name=name, arguments={}, user_jid=None, chat_jid=None)
        return resp

    ai.generate_reply = AsyncMock(return_value=resp)
    ai.generate_reply_with_tools = AsyncMock(side_effect=with_tools)
    executor = AsyncMock(is_enabled=True)
    executor.execute = AsyncMock(return_value=json.dumps({"status": "success"}))
    conv = AsyncMock()
    conv.execute = AsyncMock(side_effect=lambda _chat, limit: history[:limit])
    classifier = AsyncMock()
    classifier.classify = AsyncMock(return_value=IntentDecision(intent="chat", tool_names=[]))
    return AIReplyUseCase(ai_service=ai, get_conv_uc=conv, tool_executor=executor, intent_classifier=classifier), ai


def _history(trigger: Message, request: str = "Hapus transaksi kopi", ask: str = ASK) -> list[Message]:
    return [trigger, _msg(ask, outbound=True), _msg(request)]


@pytest.mark.parametrize(
    "text", ["Yang 7rb", "2", "yang 7rb aja", "nomor 2 aja ya", "yg kopi 7rb bca", "pake yang kas aja"]
)
async def test_choice_after_delete_question_gets_delete_tools(text: str) -> None:
    trigger = _msg(text)
    uc, ai = _use_case(_history(trigger))
    await uc.execute(str(USER), trigger)
    names = {t.name for t in ai.generate_reply_with_tools.call_args.kwargs["tools"]}
    assert {"finance_get_transaction_detail", "finance_delete_transaction"} <= names


async def test_choice_after_budget_question_gets_budget_tools() -> None:
    trigger = _msg("500rb")
    uc, ai = _use_case(_history(trigger, "atur budget hiburan", "Berapa nominal budget hiburan?"))
    await uc.execute(str(USER), trigger)
    assert "finance_create_budget" in {t.name for t in ai.generate_reply_with_tools.call_args.kwargs["tools"]}


async def test_new_expense_right_after_a_delete_can_still_be_recorded() -> None:
    trigger = _msg("kopi 20rb")
    uc, ai = _use_case(_history(trigger))
    await uc.execute(str(USER), trigger)
    assert "finance_add_expense" in {t.name for t in ai.generate_reply_with_tools.call_args.kwargs["tools"]}


async def test_old_finance_reply_does_not_capture_a_new_message() -> None:
    trigger = _msg("3 orang")
    uc, ai = _use_case([trigger, _msg(ASK, outbound=True, age=timedelta(hours=2))])
    await uc.execute(str(USER), trigger)
    ai.generate_reply_with_tools.assert_not_called()


@pytest.mark.parametrize("ran", [(), ("finance_get_transaction_detail",)])
async def test_fabricated_delete_is_replaced(ran: tuple[str, ...]) -> None:
    trigger = _msg("Yang 7rb")
    uc, _ = _use_case(_history(trigger), FAKE, ran)
    assert (await uc.execute(str(USER), trigger)).text == UNBACKED_DELETE_REPLY


async def test_fabricated_delete_is_replaced_without_tools() -> None:
    trigger = _msg("yang itu tolong dibersihkan sekarang juga")
    uc, ai = _use_case([trigger], FAKE)
    assert (await uc.execute(str(USER), trigger)).text == UNBACKED_DELETE_REPLY
    ai.generate_reply.assert_awaited_once()


async def test_real_delete_is_kept() -> None:
    trigger = _msg("Ya")
    uc, _ = _use_case(_history(trigger), FAKE, ("finance_delete_transaction",))
    assert (await uc.execute(str(USER), trigger)).text == FAKE


async def test_fake_delete_next_to_a_real_expense_keeps_the_real_confirmation() -> None:
    trigger = _msg("catat makan 5rb dan hapus kopi")
    uc, _ = _use_case([trigger], f"Makan tercatat. {FAKE}", ("finance_add_expense",))
    text = (await uc.execute(str(USER), trigger)).text
    assert text.startswith("Makan tercatat.")
    assert "belum ada data yang dihapus" in text


@pytest.mark.parametrize(
    "reply",
    [
        FAKE,
        "Transaksi *-Rp 7.000* (ID TXN\u201120261227\u2011ABC123) sudah dihapus.",
        "Budget hiburan berhasil dihapus.",
        "Rekening GoPay sudah saya hapus.",
        "Transaksi kopi dihapus.",
    ],
)
def test_delete_claims_are_detected(reply: str) -> None:
    assert is_delete_claim(reply)


@pytest.mark.parametrize(
    "reply",
    [
        ASK,
        "Silakan pilih nomor transaksi yang ingin dihapus.",
        "Transaksi kopi belum berhasil dihapus.",
        "Transaksi itu tidak bisa dihapus.",
        "Saldo rekening akan dikembalikan. Yakin ingin menghapusnya?",
        "File di laptopmu sudah dihapus.",
    ],
)
def test_questions_and_honest_replies_are_not_delete_claims(reply: str) -> None:
    assert not is_delete_claim(reply)


# ── Klaim "tersimpan" tanpa bukti ─────────────────────────────────────────────

FAKE_SAVE = "*Catatan tersimpan*: Budi bayar parkir tunai. Berapa nominalnya?"


async def test_fabricated_save_is_replaced() -> None:
    trigger = _msg("parkir pake kas ya kemarin sore itu")
    uc, _ = _use_case([trigger], FAKE_SAVE)
    assert (await uc.execute(str(USER), trigger)).text == UNBACKED_SAVE_REPLY


async def test_saved_statement_backed_by_a_tool_is_kept() -> None:
    trigger = _msg("cek pengeluaran kemarin")
    uc, _ = _use_case([trigger], "Bensin sudah dicatat kemarin.", ("finance_get_transactions",))
    assert (await uc.execute(str(USER), trigger)).text == "Bensin sudah dicatat kemarin."


@pytest.mark.parametrize(
    "reply",
    [
        FAKE_SAVE,
        "Catatan tersimpan: bensin kemarin dibayar pakai BCA, bukan cash.",
        "Oke, sudah aku catat ya.",
        "Pengeluaran parkir sudah dicatat.",
        "Siap, transaksi tercatat.",
        "Oke, dicatat. Terima kasih infonya.",
    ],
)
def test_save_claims_are_detected(reply: str) -> None:
    assert is_save_claim(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Oke, nggak aku catat.",
        "Oke, belum dicatat ya.",
        "Siap, saya catat. Pakai rekening mana?",
        "Belum ada transaksi yang tercatat.",
        "Mau aku catat sebagai pengeluaran?",
        "Catat pengeluaranmu tiap hari biar kebiasaan.",
        "Apakah transaksi ini sudah dicatat?",
    ],
)
def test_honest_replies_are_not_save_claims(reply: str) -> None:
    assert not is_save_claim(reply)


# ── Tool untuk "ya" dan koreksi ───────────────────────────────────────────────


async def test_yes_after_llm_asked_by_itself_can_still_find_the_transaction() -> None:
    trigger = _msg("ya")
    uc, ai = _use_case(_history(trigger, "hapus transaksi bensin", "Yakin ingin menghapus transaksi bensin?"))
    await uc.execute(str(USER), trigger)
    names = {t.name for t in ai.generate_reply_with_tools.call_args.kwargs["tools"]}
    assert {"finance_get_transaction_detail", "finance_delete_transaction", "finance_delete_account"} <= names


async def test_three_word_confirmation_is_understood() -> None:
    trigger = _msg("iya hapus aja")
    ask = "Konfirmasi Hapus Transaksi: makan siang Rp 35.000. Balas ya untuk menghapus."
    uc, ai = _use_case(_history(trigger, "hapus catatan makan siang kemarin", ask))
    await uc.execute(str(USER), trigger)
    names = {t.name for t in ai.generate_reply_with_tools.call_args.kwargs["tools"]}
    assert {"finance_get_transaction_detail", "finance_delete_transaction"} <= names


async def test_yes_to_an_offer_to_record_gets_the_record_tool() -> None:
    trigger = _msg("ya")
    uc, ai = _use_case(_history(trigger, "bayar laundry 40rb", "Mau aku catat transaksi ini dari Kas?"))
    await uc.execute(str(USER), trigger)
    assert "finance_add_expense" in {t.name for t in ai.generate_reply_with_tools.call_args.kwargs["tools"]}


@pytest.mark.parametrize("picked", ["finance_update_transaction", "finance_delete_transaction"])
def test_edit_tool_picked_by_classifier_comes_with_the_search_tool(picked: str) -> None:
    names = {t.name for t in select_tools("finance", "eh salah, harusnya 16rb", [picked]) or []}
    assert {picked, "finance_get_transaction_detail"} <= names


@pytest.mark.parametrize("text", ["parkir lima ribu pake kas", "tadi abis dua puluh ribu", "dikasih om sejuta"])
def test_amount_in_words_goes_to_the_classifier(text: str) -> None:
    assert needs_llm_classification(text, "chat")


# ── Klaim "diperbarui" tanpa bukti ────────────────────────────────────────────

RECORDED = "*Pengeluaran Dicatat*\n\n• Jumlah: Rp 15.000\n• Rekening: GoPay"
FAKE_UPDATE = "*Pengeluaran Diperbarui*\n\n• Jumlah: Rp 16.000\n• Rekening: GoPay"


@pytest.mark.parametrize("succeeded", [(), ("finance_get_transaction_detail",)])
async def test_fabricated_update_is_replaced(succeeded: tuple[str, ...]) -> None:
    trigger = _msg("eh salah, harusnya 16rb")
    history = _history(trigger, "beli roti 15rb pake gopay", RECORDED)
    uc, _ = _use_case(history, FAKE_UPDATE, succeeded)
    assert (await uc.execute(str(USER), trigger)).text == UNBACKED_UPDATE_REPLY


async def test_real_update_reply_is_kept() -> None:
    trigger = _msg("eh salah, harusnya 16rb")
    history = _history(trigger, "beli roti 15rb pake gopay", RECORDED)
    uc, _ = _use_case(history, FAKE_UPDATE, ("finance_update_transaction",))
    assert (await uc.execute(str(USER), trigger)).text == FAKE_UPDATE


@pytest.mark.parametrize(
    "reply", [FAKE_UPDATE, "Transaksi roti sudah diubah jadi Rp 16.000.", "Oke, sudah aku koreksi ya."]
)
def test_update_claims_are_detected(reply: str) -> None:
    assert is_update_claim(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "Transaksi belum diubah.",
        "Transaksi mana yang mau diubah?",
        "Pengeluaran bisa diubah lewat perintah ubah transaksi.",
        "Jadwal kereta sudah diperbarui oleh KAI.",
    ],
)
def test_other_replies_are_not_update_claims(reply: str) -> None:
    assert not is_update_claim(reply)


@pytest.mark.parametrize(
    "text", ["eh salah, harusnya 16rb", "harusnya 16rb", "bukan 15rb tapi 16rb", "maksudku pake bca", "ralat, 16rb ya"]
)
async def test_correction_right_after_recording_gets_edit_tools(text: str) -> None:
    """Classifier (yang tidak melihat percakapan) kadang menganggapnya obrolan, jadi jangan bergantung padanya."""
    trigger = _msg(text)
    uc, ai = _use_case(_history(trigger, "beli roti 15rb pake gopay", RECORDED))
    await uc.execute(str(USER), trigger)
    names = {t.name for t in ai.generate_reply_with_tools.call_args.kwargs["tools"]}
    assert {"finance_get_transaction_detail", "finance_update_transaction"} <= names


@pytest.mark.parametrize("text", ["maksudnya gimana tuh?", "salah satu temenku ulang tahun besok lho"])
async def test_chat_after_recording_stays_chat(text: str) -> None:
    trigger = _msg(text)
    uc, ai = _use_case(_history(trigger, "beli roti 15rb pake gopay", RECORDED))
    await uc.execute(str(USER), trigger)
    ai.generate_reply_with_tools.assert_not_called()


async def test_correction_without_finance_context_stays_chat() -> None:
    trigger = _msg("harusnya jam 16 ya")
    uc, ai = _use_case(_history(trigger, "kereta jam berapa", "Keretanya jam 15."))
    await uc.execute(str(USER), trigger)
    ai.generate_reply_with_tools.assert_not_called()
