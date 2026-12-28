"""Tarik tunai memindahkan uang ke Kas, jadi LLM tidak ditawari tool pengeluaran."""

import pytest

from whatsapp_platform.infrastructure.ai.constants import classify_intent
from whatsapp_platform.infrastructure.ai.tool_policy import select_tools


def _names(text: str, picked: list[str] | None = None) -> set[str]:
    return {t.name for t in select_tools("finance", text, picked) or []}


@pytest.mark.parametrize(
    "text",
    [
        "tarik tunai 200rb dari bca", "ambil uang tunai 100rb dari bca", "narik cash 50rb bca",
        "tarik uang 300rb di atm bca",
    ],
)
def test_withdrawal_offers_transfer_not_expense(text: str) -> None:
    assert classify_intent(text) == "finance"
    names = _names(text)
    assert "finance_transfer" in names
    assert "finance_add_expense" not in names


@pytest.mark.parametrize(
    "text", ["biaya admin tarik tunai 6500 dari bca", "tarik tunai 200rb dari bca, beli kopi 20rb"]
)
def test_fees_and_mixed_messages_can_still_be_expenses(text: str) -> None:
    assert "finance_add_expense" in _names(text)


def test_question_about_withdrawal_stays_chat() -> None:
    assert classify_intent("cara tarik tunai tanpa kartu gimana?") == "chat"


def test_transfer_picked_by_classifier_can_become_an_expense() -> None:
    assert "finance_add_expense" in _names("kirimin ibu 500rb dari bca", ["finance_transfer"])
