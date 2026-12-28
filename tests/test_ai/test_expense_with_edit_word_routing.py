"""Pengeluaran yang memuat kata "ganti"/"edit" harus tetap bisa dicatat."""

import pytest

from whatsapp_platform.infrastructure.ai.tool_policy import select_tools


def _names(text: str) -> set[str]:
    return {t.name for t in select_tools("finance", text) or []}


@pytest.mark.parametrize(
    "text",
    [
        "ganti oli motor 150rb",
        "bayar edit video 200rb",
        "bayar ganti ban 300.000 pakai kas",
        "bayar ganti oli 150000",
        "beli penghapus 5rb",
    ],
)
def test_expense_with_edit_word_offers_add_expense(text: str) -> None:
    assert "finance_add_expense" in _names(text)


def test_ambiguous_message_still_offers_edit_tools() -> None:
    assert {"finance_get_transaction_detail", "finance_update_transaction"} <= _names("ganti harga kopi 20rb")


@pytest.mark.parametrize(
    "text",
    [
        "ubah harga kopi 20rb",
        "ganti kopi tadi jadi 20rb",
        "koreksi kopi 20rb",
        "hapus transaksi kopi 20rb",
        "salah catat, kopi harusnya 20rb",
        "ganti kategori TXN-20261220-ABC123",
        "ganti tanggal transaksi kopi ke 2026-12-01",
    ],
)
def test_clear_edit_does_not_offer_add_expense(text: str) -> None:
    assert "finance_add_expense" not in _names(text)
