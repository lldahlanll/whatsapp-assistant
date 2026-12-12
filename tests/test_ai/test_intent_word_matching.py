"""classify_intent mencocokkan kata utuh (plus imbuhan wajar), bukan potongan kata.

Sebelumnya `kw in text` membuat "ruang" ⊃ "uang", "terlambat" ⊃ "lambat", "report" ⊃ "port",
sehingga obrolan biasa dikirim ke prompt & tool finance.
"""

import pytest

from whatsapp_platform.infrastructure.ai.constants import classify_intent


@pytest.mark.parametrize(
    "text",
    [
        "keputusan rapat di ruang tengah",  # putus, uang
        "aku terlambat masuk kantor",  # lambat
        "buang sampah jam 5",  # uang
        "beliau sudah datang",  # beli
        "tolong report ke atasan",  # port
        "support tim marketing bagus",  # port
        "notaris datang besok",  # nota
        "akuntansi itu susah",  # akun
        "dia diputusin pacarnya",  # putus
        "aku menghargai bantuanmu",  # harga
    ],
)
def test_substring_of_another_word_is_plain_chat(text: str) -> None:
    assert classify_intent(text) == "chat"


@pytest.mark.parametrize(
    "text",
    [
        "bayar listrik 200rb",
        "tadi dibayar 50rb",
        "beliin pulsa",
        "membeli sepatu",
        "saldonya berapa",
        "uangku tinggal sedikit",
        "top-up gopay 100rb",
        "catetin dong",
        "nyetor ke bca",
        "gajiku sudah masuk",
        "tf 50rb ke dana",
        "diganti jadi 30rb",
        "dihapus aja yang 20rb",
        "laporan keuangan bulan ini",
        "jualan hari ini laku",
    ],
)
def test_finance_words_with_affixes_still_finance(text: str) -> None:
    assert classify_intent(text) == "finance"


@pytest.mark.parametrize(
    "text",
    ["internetnya lemot", "cek cpu router", "port 8080 kebuka nggak"],
)
def test_network_topics_are_plain_chat(text: str) -> None:
    """Fitur network sudah dihapus: topik jaringan diperlakukan sebagai obrolan biasa."""
    assert classify_intent(text) == "chat"


def test_finance_word_alongside_network_topic_is_finance() -> None:
    assert classify_intent("router lemot, saldo berapa") == "finance"


def test_amount_with_unrelated_word_containing_verb_is_chat() -> None:
    """'terjadi' memuat 'jadi'; tanpa kata kerja finance utuh, nominal saja tidak cukup."""
    assert classify_intent("kejadian 50rb orang datang") == "chat"
