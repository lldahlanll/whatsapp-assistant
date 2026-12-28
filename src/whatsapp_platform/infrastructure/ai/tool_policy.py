"""Memilih alat bantu (tools) yang relevan saja untuk dikirim ke AI berdasarkan isi pesan pengguna."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from whatsapp_platform.infrastructure.ai.amount_words import AMOUNT_WORDS
from whatsapp_platform.infrastructure.ai.constants import (
    BUDGET_TERMS,
    TRANSFER_VERB_PATTERN,
    is_cash_withdrawal,
    is_spending_question,
    is_transaction_edit,
)
from whatsapp_platform.infrastructure.ai.tool_schema import ToolDefinition
from whatsapp_platform.infrastructure.finance.tool_schema import FINANCE_TOOLS

if TYPE_CHECKING:
    from whatsapp_platform.infrastructure.ai.constants import IntentType


# Pemetaan alat bantu berdasarkan nama untuk pencarian cepat
_FINANCE_TOOL_MAP: dict[str, ToolDefinition] = {t.name: t for t in FINANCE_TOOLS}

_MUTATION_TOOL_NAMES: tuple[str, ...] = (
    "finance_add_expense",
    "finance_add_income",
    "finance_transfer",
    "finance_get_balance",
    "finance_get_accounts",
    "finance_get_categories",
)
_BARE_DELETE_WORDS = frozenset({"hapus", "aja", "saja", "itu", "ini", "dong", "deh", "sekarang", "tolong"})
_EDIT_TOOL_NAMES: tuple[str, ...] = (
    "finance_get_transaction_detail",
    "finance_update_transaction",
    "finance_delete_transaction",
    "finance_get_transactions",
)

# "ganti oli motor 150rb" / "bayar edit video 200rb": ada nominal tetapi tidak ada kata koreksi yang
# tegas, jadi bisa saja pengeluaran baru. Nominal tanpa satuan dibatasi agar tanggal/ID tidak ikut.
_AMOUNT = re.compile(
    r"\brp\.?\s*\d|\b\d+(?:[.,]\d+)?\s*(?:rb|ribu|k|jt|juta)\b|(?<![\w.-])(?:\d{1,3}(?:\.\d{3})+|\d{4,})(?![\w-])"
    rf"|{AMOUNT_WORDS}",
    re.IGNORECASE,
)
_CLEAR_EDIT = re.compile(
    r"\b(?:(?:di|meng)?(?:ubah|hapus|koreksi)(?:kan|in)?|revisi|salah|batal(?:kan|in)?|cancel|jadi"
    r"|edit\s+(?:transaksi|catatan|harga|nominal))\b",
    re.IGNORECASE,
)


def count_amounts(text: str | None) -> int:
    """Berapa nominal uang yang disebut dalam pesan."""
    return len(_AMOUNT.findall(text or ""))


# "beli kopi 20rb terus tampilkan riwayat": kata kerja catat mendahului kata riwayat.
_RECORD_THEN_HISTORY = re.compile(
    r"\b(?:beli|bayar|catat|catet|belanja|jajan|transfer|tf|top\s?up|isi)\b.*"
    r"\b(?:riwayat|histori|history|transaksi|tampilkan|listkan)\b",
    re.IGNORECASE,
)
_READ_FIRST = re.compile(r"^\W*(?:cek|lihat|liat|tampilkan|listkan|riwayat|histori|history|daftar|cari)\b", re.IGNORECASE)
_PAID_SERVICE = re.compile(r"\b(?:bayar|beli|biaya|jasa|ongkos|servis|service)\b", re.IGNORECASE)
_ACCOUNT_WORD = re.compile(r"\b(?:rekening|akun|dompet|kas)(?:ku|nya)?\b", re.IGNORECASE)
_TRANSACTION_WORD = re.compile(r"\b(?:transaksi|catatan|pencatatan)(?:ku|nya)?\b", re.IGNORECASE)
# "ingetin X, catat juga Y 50rb": dua permintaan. "ingetin catat pengeluaran 50rb" hanya pengingat.
_RECORD_REQUEST = re.compile(
    r"(?:^\W*|[,.;]\s*|\b(?:dan|terus|trus|lalu|sekalian|juga)\s+)"
    r"(?:tolong\s+|sekalian\s+|juga\s+)?(?:catat|catet)\b",
    re.IGNORECASE,
)


def _records_then_shows_history(lower: str) -> bool:
    return bool(count_amounts(lower) and _RECORD_THEN_HISTORY.search(lower) and not _READ_FIRST.search(lower))


def wants_recording(text: str) -> bool:
    """True bila pesan pengingat juga meminta mencatat transaksi dengan nominal."""
    return bool(_RECORD_REQUEST.search(text)) and count_amounts(text) > 0


def recording_tools() -> list[ToolDefinition]:
    return [_FINANCE_TOOL_MAP[n] for n in _MUTATION_TOOL_NAMES if n in _FINANCE_TOOL_MAP]


def is_confirmation_reply(lower: str) -> bool:
    """Hanya balasan pendek ("ya", "iya, buatkan", "ya hapus aja") yang dianggap konfirmasi.

    "saldo berapa ya" atau "mahal ya" bukan jawaban atas prompt konfirmasi, dan "hapus aja" menjawab
    konfirmasi sedangkan "hapus budget hiburan" adalah perintah baru.
    """
    words = re.findall(r"\w+", lower)
    return len(words) <= 3 and (
        any(kw in words for kw in (
            "ya", "iya", "y", "yes", "oke", "ok", "lanjut", "lanjutkan",
            "yakin", "benar", "betul", "setuju",
        ))
        or ("hapus" in words and set(words) <= _BARE_DELETE_WORDS)
    )


def _may_be_new_transaction(lower: str) -> bool:
    return bool(_AMOUNT.search(lower)) and not _CLEAR_EDIT.search(lower)


def select_tools(
    intent: IntentType, text: str, finance_tool_names: list[str] | None = None
) -> list[ToolDefinition] | None:
    """Mengembalikan daftar alat bantu yang sesuai dengan topik pesan.

    ``finance_tool_names`` (pilihan classifier LLM) didahulukan dari pencocokan kata kunci.
    """
    if intent in ("simple_chat", "chat"):
        return None

    lower = text.lower() if text else ""

    if intent == "finance":
        wanted = list(finance_tool_names or [])
        if {"finance_update_transaction", "finance_delete_transaction"} & set(wanted):
            # Ubah/hapus butuh ID, jadi tool pencarinya harus ikut.
            wanted = list(dict.fromkeys([*wanted, *_EDIT_TOOL_NAMES]))
        if "finance_transfer" in wanted and not is_cash_withdrawal(lower):
            # "transfer ke ibu" ternyata pengeluaran: LLM harus bisa mencatatnya.
            wanted = list(dict.fromkeys([*wanted, *_MUTATION_TOOL_NAMES]))
        chosen = [_FINANCE_TOOL_MAP[n] for n in wanted if n in _FINANCE_TOOL_MAP]
        return chosen or _select_finance_tools(lower)

    return None


def select_followup_tool_names(text: str, earlier_requests: list[str]) -> list[str] | None:
    """Tool untuk jawaban pendek atas balasan finance bot ("Yang 7rb", "ya"); None bila teksnya jelas sendiri.

    ``earlier_requests``: pesan user sebelumnya, terbaru dulu. Tool dari permintaan terakhir yang jelas
    digabung dengan tool catat dan ubah, karena "kopi 20rb" bisa juga pengeluaran baru.
    """
    own = match_finance_tools(text.lower()) or []
    if own and not is_confirmation_reply(text.lower()):
        return None
    earlier = next(
        (tools for t in earlier_requests
         if not is_confirmation_reply(t.lower()) and (tools := match_finance_tools(t.lower()))),
        [],
    )
    # "ya" hanya menjalankan yang diminta sebelumnya; pilihan seperti "kopi 20rb" bisa juga pengeluaran baru.
    extra = () if own else (*_MUTATION_TOOL_NAMES, *_EDIT_TOOL_NAMES)
    return list(dict.fromkeys([*(t.name for t in [*own, *earlier]), *extra]))


def _select_finance_tools(lower: str) -> list[ToolDefinition]:
    """Select specific finance sub-tools based on message keywords (all tools if none match)."""
    return match_finance_tools(lower) or FINANCE_TOOLS


def match_finance_tools(lower: str) -> list[ToolDefinition] | None:
    """Sub-tool finance yang cocok dengan kata kunci pesan; None jika tidak ada yang cocok."""
    is_budget = any(kw in lower for kw in BUDGET_TERMS)
    is_reset = any(kw in lower for kw in (
        "hapus semua", "bersihkan semua", "mulai dari nol", "hapus data keuangan",
    )) or ("reset" in lower and not _PAID_SERVICE.search(lower))  # "bayar reset hp" bukan reset data
    is_history_query = any(kw in lower for kw in (
        "riwayat", "histori", "history", "transaksi", "terakhir",
        "list transaksi", "listkan", "tampilkan", "lihat transaksi",
    ))
    is_mutation = any(kw in lower for kw in (
        "catat", "catet", "bayar", "beli", "transfer", "pengeluaran",
        "pemasukan", "gaji", "belanja", "kirim", "keluar", "masuk",
        "top up", "topup", "top-up", "isi saldo", "tambah saldo",
        "tambahkan saldo", "tambah uang", "tambahkan uang", "isi ulang",
        "setor", "setor tunai", "deposit", "masukin", "masukkan",
    )) or bool(TRANSFER_VERB_PATTERN.search(lower))
    is_report = any(kw in lower for kw in ("rekap", "laporan", "summary", "bulan ini"))
    is_account_create = any(kw in lower for kw in (
        "buat rekening", "bikin rekening", "tambah rekening", "tambahkan rekening",
        "rekening baru", "buka rekening", "buat akun", "bikin akun", "tambah akun",
        "tambahkan akun", "akun baru", "buka akun", "bikin dompet", "tambah dompet",
    ))
    is_modify_or_delete = any(kw in lower for kw in (
        "hapus", "ubah", "koreksi", "edit", "salah", "batalkan", "cancel", "ganti",
    ))
    is_account_query = any(kw in lower for kw in (
        "daftar rekening", "daftar akun", "akun apa", "rekening apa",
        "dompet apa", "akun saya", "rekening saya", "punya rekening",
        "list rekening", "lihat rekening", "cek rekening",
    ))
    is_balance_query = any(kw in lower for kw in (
        "saldo", "berapa uang", "berapa duit", "berapa sisa", "cek saldo",
    ))
    is_confirmation = is_confirmation_reply(lower)
    is_kategori_query = any(kw in lower for kw in ("kategori", "kategori apa"))
    is_category_manage = "kategori" in lower and any(kw in lower for kw in (
        "tambah", "buat", "bikin", "baru", "hapus", "buang",
    ))

    names: list[str] = []

    # Sebelum is_confirmation: "hapus kategori kopi" memuat kata "hapus" (juga kata konfirmasi).
    if is_category_manage:
        names = ["finance_create_category", "finance_delete_category", "finance_get_categories"]
        if is_budget:
            names += ["finance_create_budget", "finance_list_budgets"]
    elif is_confirmation:
        names = [
            "finance_delete_account",
            "finance_delete_transaction",
            "finance_reset_data",
            "finance_get_accounts",
            "finance_get_balance",
            # "iya, buatkan" setelah bot menawarkan kategori baru (lalu budget-nya).
            "finance_create_category",
            "finance_create_budget",
        ]
    elif is_reset:
        names = ["finance_reset_data"]
    elif is_account_create:
        names = ["finance_create_account", "finance_get_accounts", "finance_get_balance"]
    elif is_budget:
        names = [
            "finance_create_budget",
            "finance_get_budget",
            "finance_list_budgets",
            "finance_delete_budget",
            "finance_get_categories",
            "finance_create_category",
        ]
    elif is_transaction_edit(lower):
        names = list(_EDIT_TOOL_NAMES)
    elif is_modify_or_delete and _may_be_new_transaction(lower):
        # LLM yang memutuskan: catat baru atau ubah transaksi lama.
        names = [*_MUTATION_TOOL_NAMES, *_EDIT_TOOL_NAMES]
    elif is_modify_or_delete:
        # Tentukan lebih spesifik: hapus rekening vs hapus transaksi vs hapus budget
        if _TRANSACTION_WORD.search(lower):  # "hapus transaksi parkir dari kas"
            names = list(_EDIT_TOOL_NAMES)
        elif _ACCOUNT_WORD.search(lower):
            names = ["finance_delete_account", "finance_get_accounts"]
        elif any(kw in lower for kw in BUDGET_TERMS):
            names = ["finance_delete_budget", "finance_list_budgets"]
        else:
            names = list(_EDIT_TOOL_NAMES)
    elif is_cash_withdrawal(lower) and count_amounts(lower) == 1:
        names = ["finance_transfer", "finance_get_accounts"]
    elif is_spending_question(lower) and not count_amounts(lower):
        names = ["finance_get_transactions", "finance_get_expense_summary", "finance_get_monthly_report"]
    elif is_history_query and _records_then_shows_history(lower):
        names = [*_MUTATION_TOOL_NAMES, "finance_get_transactions"]
    elif is_history_query:
        names = ["finance_get_transactions"]
    elif is_account_query:
        names = ["finance_get_accounts", "finance_get_balance"]
    elif is_kategori_query:
        names = ["finance_get_categories"]
    elif is_mutation:
        names = list(_MUTATION_TOOL_NAMES)
    elif is_report:
        names = [
            "finance_get_monthly_report",
            "finance_get_expense_summary",
            "finance_get_transactions",
            "finance_get_balance",
            "finance_list_budgets",
        ]
    elif is_balance_query:
        names = ["finance_get_balance"]
    else:
        return None

    selected = [_FINANCE_TOOL_MAP[n] for n in names if n in _FINANCE_TOOL_MAP]
    return selected or None
