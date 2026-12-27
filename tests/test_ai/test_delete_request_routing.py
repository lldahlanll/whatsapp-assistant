"""Perintah hapus yang pendek bukan jawaban konfirmasi, jadi tool hapus yang tepat harus ditawarkan."""

import pytest

from whatsapp_platform.infrastructure.ai.tool_policy import select_tools


def _names(text: str) -> set[str]:
    return {t.name for t in select_tools("finance", text) or []}


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("Hapus budget hiburan", "finance_delete_budget"),
        ("hapus anggaran makan", "finance_delete_budget"),
        ("hapus transaksi kopi", "finance_get_transaction_detail"),
        ("hapus rekening GoPay", "finance_delete_account"),
        ("hapus semua data", "finance_reset_data"),
    ],
)
def test_short_delete_request_offers_the_matching_tool(text: str, tool: str) -> None:
    assert tool in _names(text)


@pytest.mark.parametrize("text", ["hapus", "hapus aja", "ya hapus", "iya, hapus saja", "oke hapus transaksinya"])
def test_delete_answer_is_still_a_confirmation(text: str) -> None:
    assert {"finance_delete_account", "finance_delete_transaction", "finance_reset_data"} <= _names(text)
