"""Pertanyaan tentang belanja yang sudah terjadi harus mendapat tool baca, bukan tool pencatatan."""

import pytest

from whatsapp_platform.infrastructure.ai.constants import classify_intent
from whatsapp_platform.infrastructure.ai.tool_policy import select_tools


def _names(text: str) -> set[str]:
    return {t.name for t in select_tools("finance", text) or []}


@pytest.mark.parametrize(
    "text",
    [
        "kemarin aku beli apa aja?",
        "bulan ini paling boros di apa ya?",
        "hari ini habis berapa?",
        "minggu ini jajan berapa ya",
        "berapa pengeluaran bulan ini",
        "total pengeluaranku kemarin berapa?",
        "bulan lalu duitku habis buat apa aja sih",
        "tadi belanja apa saja ya",
    ],
)
def test_spending_question_gets_read_tools(text: str) -> None:
    assert classify_intent(text) == "finance"
    names = _names(text)
    assert {"finance_get_transactions", "finance_get_expense_summary"} <= names
    assert "finance_add_expense" not in names


@pytest.mark.parametrize(
    "text",
    [
        "kemarin beli bakso 22rb pake kas",
        "hari ini beli kopi dua puluh ribu, sisa berapa ya",
        "beli kopi",
        "bayar parkir pake kas",
    ],
)
def test_recording_still_gets_the_record_tool(text: str) -> None:
    assert "finance_add_expense" in _names(text)


@pytest.mark.parametrize(
    "text",
    [
        "mobil apa yang paling boros bensin?",
        "kemarin kamu keluar ke mana aja?",
        "hari ini jam berapa buka puasa?",
        "tadi keluar jam berapa",
    ],
)
def test_other_questions_stay_chat(text: str) -> None:
    assert classify_intent(text) == "chat"


def test_budget_question_keeps_budget_tools() -> None:
    assert "finance_get_budget" in _names("budget makan bulan ini habis berapa?")
