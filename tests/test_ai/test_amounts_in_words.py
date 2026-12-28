"""Nominal yang ditulis dengan kata ("tiga puluh ribu") diperlakukan sama dengan "30rb"."""

import pytest

from whatsapp_platform.infrastructure.ai.claim_guard import is_unbacked_finance_action_claim
from whatsapp_platform.infrastructure.ai.tool_policy import count_amounts, select_tools


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("makan tiga puluh ribu dan parkir lima ribu", 2),
        ("kopi dua puluh lima ribu, roti sepuluh ribu, parkir seribu", 3),
        ("makan 30rb dan parkir lima ribu", 2),
        ("Parkir Lima Ribu", 1),
        ("bayar kos dua juta lima ratus ribu", 1),
        ("gajian satu setengah juta", 1),
        ("dikasih om sejuta", 1),
        ("beli dua kopi lima belas ribu", 1),
        ("beli dua kopi dan tiga roti", 0),
        ("ada ribuan orang, jutaan malah", 0),
        ("catat tanggal dua puluh lima", 0),
    ],
)
def test_amounts_in_words_are_counted(text: str, expected: int) -> None:
    assert count_amounts(text) == expected


def test_new_expense_with_an_edit_word_offers_the_record_tool() -> None:
    names = {t.name for t in select_tools("finance", "ganti oli motor seratus lima puluh ribu") or []}
    assert "finance_add_expense" in names


def test_false_record_claim_is_caught_for_amounts_in_words() -> None:
    reply = "Pengeluaran parkir sudah dicatat."
    assert is_unbacked_finance_action_claim("catat parkir 5rb", reply)
    assert is_unbacked_finance_action_claim("catat parkir lima ribu", reply)
