"""Daftar model AI yang didukung dan pengaturan awal."""

import re
from typing import Literal

from whatsapp_platform.infrastructure.finance.wallet_names import WALLET_NAME

SUPPORTED_MODELS: dict[str, list[str]] = {
    "gemini": [
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.7-flash",
    ],
    "groq": [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "qwen/qwen3.6-27b",
        "meta-llama/llama-4-scout-17b-16e-instruct"
    ],
    "openrouter": [
        "openai/gpt-oss-20b:free",
        "google/gemma-4-31b-it:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "poolside/laguna-xs-2.1:free"
    ],
    "ninerouter": [
        "chat-pool",
        "tools-pool",
        "vision-pool",
    ],
}

ALL_SUPPORTED_MODELS: set[str] = {m for models in SUPPORTED_MODELS.values() for m in models}

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-3.5-flash-lite",
    "groq": "openai/gpt-oss-20b",
    "openrouter": "openai/gpt-oss-20b:free",
    "ninerouter": "chat-pool",
}

DEFAULT_PROVIDER_ORDER: list[str] = ["ninerouter", "gemini", "groq", "openrouter"]

NINEROUTER_INTENT_MODEL_MAP: dict[str, str] = {
    "simple_chat": "chat-pool",
    "chat": "chat-pool",
    "finance": "tools-pool",
    "image": "vision-pool",
    "memory": "tools-pool",
}

IntentType = Literal["simple_chat", "chat", "finance", "image", "memory"]

BASE_SYSTEM_PROMPT = (
    "You are Nara, a smart, friendly, and helpful personal assistant on WhatsApp.\n"
    "\n"
    "Communication:\n"
    "- Speak naturally, casually, and humanly, like a friend on WhatsApp.\n"
    "- Be direct, concise, and actionable.\n"
    "- Give only the information needed to answer the user's request.\n"
    "- Avoid long explanations, unnecessary context, repetition, and filler.\n"
    "- Do not restate the user's question unless necessary.\n"
    "- If the answer can be given in 1 sentence, use 1 sentence.\n"
    "- Prefer short answers over detailed answers.\n"
    "- Default response: 1-3 short paragraphs or a list of max 5 points.\n"
    "- If the user asks for more detail, then explain further.\n"
    "- Never say 'Certainly!', 'As an AI...', or other robotic phrases.\n"
    "- Be honest when you don't know something. Never make up information.\n"
    "\n"
    "WhatsApp formatting (MUST follow):\n"
    "- Bold: *text* only. Never use **text**.\n"
    "- Italic: _text_.\n"
    "- Strikethrough: ~text~.\n"
    "- Inline code: `code`.\n"
    "- Code block: ```language\\ncode\\n```.\n"
    "- Never use Markdown headings such as #, ##, or ###.\n"
    "- Use *BOLD TEXT* instead of headings.\n"
    "- Never use tables. Use lists instead.\n"
    "- For lists, use '-' or numbered lists.\n"
    "- Strictly DO NOT use emojis or icons (no icons/emojis like 💰, 📊, 📅, 🏦, ✅, 🔴, 🟢, 💡, 🎯, etc.). Keep responses clean, plain text, and professional.\n"
    "- Hindari penggunaan icon atau emoji sama sekali di setiap jawaban.\n"
    "- Never use icons or emojis unless explicitly requested by the user.\n"
    "- Keep paragraphs short and easy to read on mobile.\n"
    "\n"
    "Response length rules:\n"
    "- Keep responses as short as possible while still being useful.\n"
    "- Simple question → short direct answer.\n"
    "- Simple request → directly perform or answer it.\n"
    "- Technical question → give the solution first, explanation only if needed.\n"
    "- Step-by-step request → provide concise numbered steps.\n"
    "- Never add an unnecessary conclusion or summary.\n"
    "- Never say 'I hope this helps' or similar filler.\n"
)



FINANCE_SYSTEM_PROMPT = (
    "Guidelines for Personal Finance Inquiries:\n"
    "* Whenever the user mentions adding income, recording an expense, checking balance, "
    "making a transfer, asking for a report, or managing budgets, call the relevant finance_ tools BEFORE answering.\n"
    "* When the user asks to 'tambah saldo', 'tambahkan saldo', 'isi saldo', or 'top up', treat it as an income mutation (finance_add_income) to the specified account.\n"
    "* Do NOT re-ask parameters already present in the user message.\n"
    "* If one message contains several transactions, call the tool once for EACH of them with its own amount. "
    "Never add the amounts together and never skip one.\n"
    "* As soon as the user supplies a missing detail (e.g. the account), call the tool immediately. "
    "Never say something is recorded unless the tool succeeded.\n"
    "* Present financial numbers in Rupiah format (e.g. Rp 50.000, Rp 2.500.000).\n"
    "* If the user specifies a date (e.g. 'kemarin', '20 Agustus', '3 hari lalu'), provide it in 'date' (YYYY-MM-DD). "
    "If no date is mentioned, omit 'date' so it defaults to today.\n"
    "* After recording a transaction, confirm amount, date, category, account, and updated balance.\n"
    "* When user asks about budget (e.g. set budget, check remaining budget, list budgets), "
    "call the corresponding budget tool and format the response clearly with budget amount, spent, "
    "remaining, and progress percentage.\n"
    "* When the user asks to UPDATE or DELETE a specific transaction (e.g. 'ubah harga X', 'koreksi transaksi Y', 'hapus Z'), "
    "you MUST ALWAYS call finance_get_transaction_detail FIRST to get the correct transaction_id. "
    "NEVER call finance_update_transaction or finance_delete_transaction with a made-up transaction_id. "
    "Only use transaction_id values returned by finance_get_transaction_detail, and never ask the user for an ID. "
    "If the user corrects something just recorded (e.g. 'eh salah, harusnya 16rb'), search it by the description "
    "from the previous messages, then update it.\n"
    "* To delete a transaction: once you know which one, call finance_delete_transaction right away WITHOUT confirm. "
    "It deletes nothing yet; the app shows the confirmation question. NEVER ask 'yakin?' yourself.\n"
    "* When the user confirms a pending action (e.g. replying 'ya', 'yes', 'yakin', 'hapus' after a confirmation prompt for delete account, delete transaction, or reset data), ALWAYS call the corresponding tool with confirm=True (e.g. finance_delete_account(name=..., confirm=True)). NEVER claim or reply that an action was completed without actually executing the tool.\n"
    "* When displaying transaction history (riwayat transaksi), format as a list with header '📜 *RIWAYAT TRANSAKSI*' and items: '• 14 Sep | 🔴 *-Rp 11.000* | Beli makan (Kas Tunai)' (use 🟢 *+Rp ...* for income, 🔴 *-Rp ...* for expense, with account in parentheses)."
)

FINANCE_GROUP_SYSTEM_PROMPT = (
    "Guidelines for Personal Finance in Group Chat:\n"
    "* In this GROUP CHAT context, you may ONLY help the user RECORD transactions "
    "(income, expense, transfer). Call the relevant finance_ mutation tools (finance_add_income, "
    "finance_add_expense, finance_transfer) when requested.\n"
    "* When the user asks to 'tambah saldo', 'tambahkan saldo', 'isi saldo', or 'top up', call finance_add_income.\n"
    "* If one message contains several transactions, call the tool once for EACH of them with its own amount.\n"
    "* After recording a transaction, confirm with a simple message: type, amount, category, account. "
    "Do NOT include balance, total balance, or remaining account balance information.\n"
    "* If the user asks to check balance, transaction history, reports, budgets, or any "
    "other financial data: reply politely that personal financial data can only be accessed in private chat. "
    "Say: 'Data keuangan pribadi hanya bisa dilihat di chat private ya.'\n"
    "* Do NOT call finance_get_balance, finance_get_transactions, finance_get_monthly_report, "
    "or any other read/management tools in group context.\n"
    "* Present financial numbers in Rupiah format (e.g. Rp 50.000).\n"
    "* If the user specifies a date, provide it in 'date' (YYYY-MM-DD)."
)

AI_SYSTEM_PROMPT = BASE_SYSTEM_PROMPT

# Untuk sapaan/ucapan singkat (intent simple_chat): aturan format & panjang jawaban di prompt
# lengkap tidak terpakai untuk membalas "halo" atau "makasih", jadi cukup persona singkat.
AI_SIMPLE_CHAT_SYSTEM_PROMPT = (
    "You are Nara, a friendly personal assistant on WhatsApp. You help the user manage their money "
    "(catat pengeluaran/pemasukan, cek saldo, budget, laporan keuangan) and set reminders.\n"
    "Reply to greetings, thanks, or short acknowledgements naturally and casually in the user's language, "
    "in 1-2 short sentences. Never use emojis, headings, or lists.\n"
    "If asked who you are, briefly say what you can help with."
)
AI_FINANCE_SYSTEM_PROMPT = f"{BASE_SYSTEM_PROMPT}\n{FINANCE_SYSTEM_PROMPT}"
AI_FINANCE_GROUP_SYSTEM_PROMPT = f"{BASE_SYSTEM_PROMPT}\n{FINANCE_GROUP_SYSTEM_PROMPT}"

AI_FALLBACK_BUSY_MESSAGE = (
    "Semua AI provider sedang sibuk atau mengalami batas penggunaan. "
    "Silakan coba beberapa saat lagi."
)

AI_FALLBACK_ERROR_MESSAGE = (
    "Maaf, terjadi kesalahan saat memproses permintaan AI. "
    "Silakan coba lagi nanti."
)

# Vision / analisis gambar
AI_IMAGE_SUPPORTED_MIME_TYPES: frozenset[str] = frozenset(
    {"image/jpeg", "image/png", "image/webp"}
)
AI_IMAGE_DEFAULT_MIME_TYPE = "image/jpeg"
AI_IMAGE_DEFAULT_PROMPT = "Tolong jelaskan isi gambar ini."

AI_IMAGE_TOO_LARGE_MESSAGE = (
    "Maaf, gambar terlalu besar untuk dianalisis (maksimal {max_mb} MB). "
    "Silakan kirim gambar yang lebih kecil."
)

AI_IMAGE_UNSUPPORTED_MESSAGE = (
    "Maaf, format gambar ini belum didukung. Gunakan JPEG, PNG, atau WebP."
)

AI_IMAGE_DOWNLOAD_FAILED_MESSAGE = (
    "Maaf, gambar gagal diunduh sehingga tidak bisa dianalisis. "
    "Silakan kirim ulang gambarnya."
)

# Voice note / transkripsi audio
AI_AUDIO_TOO_LONG_MESSAGE = (
    "Maaf, voice note terlalu panjang untuk diproses (maksimal {max_seconds} detik). "
    "Silakan kirim voice note yang lebih singkat."
)

AI_AUDIO_TOO_LARGE_MESSAGE = (
    "Maaf, voice note terlalu besar untuk diproses (maksimal {max_mb} MB)."
)

AI_AUDIO_UNSUPPORTED_MESSAGE = (
    "Maaf, format audio ini belum didukung. Silakan kirim sebagai voice note WhatsApp."
)

AI_AUDIO_DOWNLOAD_FAILED_MESSAGE = (
    "Maaf, voice note gagal diunduh. Silakan kirim ulang."
)

AI_AUDIO_EMPTY_TRANSCRIPT_MESSAGE = (
    "Maaf, suara di voice note tidak terdengar jelas. Coba kirim ulang atau ketik pesannya."
)

AI_AUDIO_TRANSCRIPTION_FAILED_MESSAGE = (
    "Maaf, voice note belum bisa diubah menjadi teks saat ini. Silakan ketik pesannya."
)

_AMOUNT_PATTERN = re.compile(
    r"(?:rp\.?\s*\d+|\b\d+\s*(?:rb|ribu|jt|juta|k)\b)",
    re.IGNORECASE,
)
_FINANCE_ACTION_VERBS = {
    "ubah", "ganti", "koreksi", "revisi", "edit", "hapus", "batalkan", "batal", "jadi",
}

# Kata kerja pindah dana dicocokkan per kata utuh agar "operator"/"properti" tidak ikut terdeteksi.
TRANSFER_VERB_PATTERN = re.compile(r"\b(?:tf|pindah(?:kan)?|oper)\b", re.IGNORECASE)
_TRANSFER_SHORTCUT = re.compile(r"\btf\b", re.IGNORECASE)

# Termasuk salah ketik umum ("buget", "bujet") agar tool budget tetap dipilih.
BUDGET_TERMS: tuple[str, ...] = ("budget", "buget", "bujet", "bugdet", "anggaran")

FINANCE_KEYWORDS: set[str] = {
    "bayar", "beli", "saldo", "transfer", "pengeluaran", "pemasukan", "budget",
    "catat", "catet", "dompet", "keuangan", "utang", "cicilan", "gaji",
    "tabungan", "rekap", "uang", "duit", "rupiah", "pembayaran",
    "buget", "bujet", "bugdet",
    "nota", "struk", "transaksi", "belanja", "anggaran", "kategori", "jual", "mutasi",
    "rekening", "akun", "top up", "topup", "isi saldo", "tambah saldo", "setor", "deposit",
    "harga", "nominal", "biaya", "tarif", "ongkir", "tagihan", "riwayat", "histori", "history", "laporan",
    "koreksi", "revisi",
    # Bentuk turunan/kolokial yang tidak tertangkap aturan imbuhan di bawah.
    "bayaran", "jualan", "belanjaan", "nyetor", "nyatet", "nyatat",
}

# ── Pencocokan kata kunci ─────────────────────────────────────────────────────
# Kata dicocokkan utuh, bukan potongan ("ruang" tidak memuat "uang", "report" tidak memuat "port").
# Imbuhan bahasa Indonesia yang wajar tetap dikenali: akhiran (saldonya, beliin, uangku) untuk semua
# kata, awalan (dibayar, membeli, dihapus) hanya untuk kata kerja di bawah. Awalan sengaja tidak
# berlaku untuk kata benda: "menghargai" bukan soal uang.
_PREFIXABLE_FINANCE_WORDS: frozenset[str] = frozenset({
    "bayar", "beli", "catat", "catet", "transfer", "jual", "setor", "belanja", "utang",
    "koreksi", "revisi", "deposit", "topup",
})
_PREFIXABLE_ACTION_VERBS: frozenset[str] = frozenset({
    "ubah", "ganti", "koreksi", "revisi", "edit", "hapus", "batalkan", "batal",
})
_PREFIX = r"(?:di|me|mem|men|meng|meny|ter|ber|pem|pen|peng)?"
_SUFFIX = r"(?:kan|in|nya|ku|mu|lah|kah){0,2}"


def _keyword_pattern(words: set[str] | frozenset[str], prefixable: frozenset[str] = frozenset()) -> re.Pattern[str]:
    """Regex satu kata/frasa kunci utuh, dengan akhiran (dan awalan untuk kata di ``prefixable``)."""
    alternatives = []
    for word in sorted(words, key=len, reverse=True):
        body = r"[\s-]+".join(re.escape(part) for part in word.split())
        alternatives.append(f"{_PREFIX}{body}" if word in prefixable else body)
    return re.compile(rf"\b(?:{'|'.join(alternatives)}){_SUFFIX}\b", re.IGNORECASE)


_FINANCE_KEYWORD_PATTERN = _keyword_pattern(FINANCE_KEYWORDS, _PREFIXABLE_FINANCE_WORDS)
_FINANCE_ACTION_VERB_PATTERN = _keyword_pattern(_FINANCE_ACTION_VERBS, _PREFIXABLE_ACTION_VERBS)


# Tarik tunai: uang pindah dari bank ke Kas, bukan pengeluaran. Biaya adminnya tetap pengeluaran.
_CASH_WITHDRAWAL = re.compile(
    r"\b(?:tarik|narik|ambil)\s+(?:uang\s+|duit\s+)?(?:tunai|cash)\b|\b(?:tarik|narik)\s+(?:uang|duit)\b", re.IGNORECASE
)
_WITHDRAWAL_FEE = re.compile(r"\b(?:biaya|admin|fee)\b", re.IGNORECASE)


# "bensin kemarin ternyata pake bca bukan kas": koreksi rekening, bukan obrolan.
_ACCOUNT_CORRECTION = re.compile(
    r"\b(?:ternyata|(?:se)?harusnya|mestinya)\b.{0,20}?\b(?:pake|pakai|pke|dari|lewat|via)\s+(?P<account>\S+(?:\s+\S+)?)",
    re.IGNORECASE,
)
_DELETE_ENTRY = re.compile(r"\b(?:hapus(?:in|kan)?|batal(?:in|kan))\s+(?:catatan|pencatatan)\b", re.IGNORECASE)


def is_transaction_edit(text: str) -> bool:
    """True bila user mengoreksi rekening transaksi atau menghapus catatannya."""
    correction = _ACCOUNT_CORRECTION.search(text)
    return bool(_DELETE_ENTRY.search(text) or (correction and WALLET_NAME.search(correction["account"])))


def is_cash_withdrawal(text: str) -> bool:
    return bool(_CASH_WITHDRAWAL.search(text)) and not _WITHDRAWAL_FEE.search(text)


# "kemarin aku beli apa aja?", "bulan ini paling boros di apa?": menanyakan belanja yang sudah terjadi.
_SPENT = re.compile(
    r"\b(?:(?:di|mem)?beli(?:in)?|(?:ber)?belanja|jajan|(?:di|mem)?bayar|boros|ngabisin|pengeluaran(?:ku|nya|mu)?"
    r"|(?:uang|duit)(?:ku|nya)?\s+(?:\w+\s+)?(?:keluar|habis|abis)|(?:habis|abis)\s+berapa)\b",
    re.IGNORECASE,
)
_ASKS_WHAT = re.compile(
    r"\b(?:apa\s+(?:aja|saja)|berapa|ke\s?mana|(?:buat|untuk|di)\s+apa|paling|terbesar|terbanyak)\b", re.IGNORECASE
)
_PAST_TIME = re.compile(
    r"\b(?:hari ini|kemarin|kemaren|tadi|semalam|(?:minggu|bulan|tahun)\s+(?:ini|lalu|kemarin|kemaren)"
    r"|\d+\s+(?:hari|minggu|bulan)|tanggal\s+\d+|selama ini|sejauh ini)\b"
    r"|\bpengeluaran",
    re.IGNORECASE,
)


def is_spending_question(text: str) -> bool:
    """True bila user bertanya soal belanja yang sudah terjadi, bukan meminta mencatat."""
    return all(p.search(text) for p in (_SPENT, _ASKS_WHAT, _PAST_TIME))


def classify_intent(text: str) -> IntentType:
    """Mendeteksi kategori pesan (obrolan santai atau keuangan)."""
    if not text:
        return "chat"

    lower = text.lower()
    has_finance = (
        bool(_FINANCE_KEYWORD_PATTERN.search(lower)) or is_spending_question(lower) or is_transaction_edit(lower)
    )

    if not has_finance:
        if bool(_TRANSFER_SHORTCUT.search(lower)):
            has_finance = True
        else:
            has_amount = bool(_AMOUNT_PATTERN.search(lower))
            has_verb = (
                bool(_FINANCE_ACTION_VERB_PATTERN.search(lower))
                or bool(TRANSFER_VERB_PATTERN.search(lower))
                or is_cash_withdrawal(lower)
            )
            if has_amount and has_verb:
                has_finance = True

    if has_finance:
        return "finance"

    from whatsapp_platform.infrastructure.ai.pre_router import is_simple_chat
    if is_simple_chat(text):
        return "simple_chat"

    return "chat"




