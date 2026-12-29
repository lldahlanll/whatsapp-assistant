"""Pengaman: tolak klaim sukses finance dari LLM yang tidak didukung pemanggilan tool.

Jika tidak ada tool finance yang dijalankan, balasan seperti "Ditambahkan: Rp220.000"
adalah karangan LLM dan data tidak tersimpan. Balasan itu diganti peringatan jujur.
"""

import re

from whatsapp_platform.infrastructure.ai.amount_words import AMOUNT_WORDS
from whatsapp_platform.infrastructure.ai.constants import BUDGET_TERMS, FINANCE_KEYWORDS

_SUCCESS_CLAIM = re.compile(
    r"\b(?:ditambahkan|berhasil|dicatat|tercatat|tersimpan|disimpan|diatur|dihapus|dibuat|diperbarui|ditransfer)\b",
    re.IGNORECASE,
)

UNBACKED_CLAIM_REPLY = (
    "Maaf, permintaan ini belum diproses dan tidak ada data yang tersimpan. "
    "Coba ulangi dengan lebih jelas, atau pakai perintah langsung, "
    "contoh: `!finance budget transportasi 220rb`."
)


def is_unbacked_finance_claim(user_text: str | None, reply: str | None) -> bool:
    """True bila pesan user bernuansa finance dan balasan mengklaim sukses tanpa tool dijalankan."""
    if not user_text or not reply:
        return False
    lower = user_text.lower()
    if not any(k in lower for k in FINANCE_KEYWORDS) and not any(k in lower for k in BUDGET_TERMS):
        return False
    return bool(_SUCCESS_CLAIM.search(reply))


# Klaim mutasi finance yang spesifik (dipakai saat jalur tool bukan finance, mis. pesan campuran
# "ingetin bayar air besok, catat juga makan 50rb" yang dirutekan ke tool pengingat saja).
_AMOUNT = re.compile(rf"(?i)(\brp\.?\s?\d|\b\d+([.,]\d+)?\s?(rb|ribu|k|jt|juta)\b|\b\d{{4,}}\b|{AMOUNT_WORDS})")
_FINANCE_NOUN = r"(pengeluaran|pemasukan|transaksi|transfer|saldo|budget|anggaran|rekening|dompet)"
_FINANCE_VERB = r"(dicatat|tercatat|ditambahkan|tersimpan|disimpan|diatur|dihapus|diperbarui|ditransfer|berhasil)"
_FINANCE_ACTION_CLAIM = re.compile(
    rf"(?i)(\b{_FINANCE_NOUN}\b[^.\n]{{0,60}}?\b{_FINANCE_VERB}\b"
    rf"|\b{_FINANCE_VERB}\b[^.\n]{{0,30}}?\b{_FINANCE_NOUN}\b"
    r"|(\brp\.?\s?[\d.,]+|\b\d+([.,]\d+)?\s?(rb|ribu|k|jt|juta)\b)[^.\n]{0,40}?\b(dicatat|tercatat|ditambahkan|ditransfer)\b)"
)

UNBACKED_FINANCE_NOTE = (
    "⚠️ *Catatan:* transaksi/budget keuangan yang disebut di atas *belum tercatat*. "
    "Kirim ulang secara terpisah, contoh: _'catat pengeluaran makan 50rb'_."
)


def is_unbacked_finance_action_claim(user_text: str | None, reply: str | None) -> bool:
    """User menyebut nominal + kata finance, dan balasan mengklaim mutasi finance tersimpan.

    Pemanggil wajib memastikan tidak ada tool ``finance_*`` yang sukses di giliran ini.
    """
    if not user_text or not reply:
        return False
    lower = user_text.lower()
    if not _AMOUNT.search(lower):
        return False
    if not any(k in lower for k in FINANCE_KEYWORDS) and not any(k in lower for k in BUDGET_TERMS):
        return False
    # "belum dicatat, saldo tidak cukup" adalah alasan yang jujur; penyangkalan sesudah klaim tidak dihitung.
    return any(
        not _NOT_DONE.search(sentence, 0, claim.end())
        for sentence in re.split(r"(?<=[.!?])\s+|\n", reply)
        for claim in _FINANCE_ACTION_CLAIM.finditer(sentence)
    )


# ── Penghapusan ───────────────────────────────────────────────────────────────
# "Transaksi kopi telah dihapus" tanpa tool hapus yang sukses: user mengira datanya sudah hilang.

_DELETE_NOUN = re.compile(rf"(?i)\b(?:{_FINANCE_NOUN}|kategori|txn)|\brp\b")
_DELETE_DONE = re.compile(
    r"(?i)\b(?:telah|sudah|udah|berhasil)\s+(?:(?:berhasil|saya|aku)\s+)?(?:di|ku)?hapus\b|\bdihapus\W*$"
)
_NOT_DONE = re.compile(
    r"(?i)\b(?:belum|tidak|nggak|enggak|gak|ga|bukan|gagal|ingin|mau|akan|bisa|dapat|perlu|harus|jangan)\b"
)

UNBACKED_DELETE_REPLY = (
    "Maaf, belum ada data yang dihapus barusan. "
    "Cek dengan _'riwayat transaksi'_, lalu ulangi lebih lengkap, contoh: _'hapus transaksi kopi 7rb'_."
)
UNBACKED_DELETE_NOTE = "*Catatan:* belum ada data yang dihapus barusan. Kirim ulang permintaan hapusnya terpisah."


def is_delete_claim(reply: str | None) -> bool:
    """True bila balasan menyatakan data finance sudah dihapus.

    Pemanggil wajib memastikan tidak ada tool hapus yang sukses di giliran ini.
    """
    return any(
        _DELETE_NOUN.search(line) and _DELETE_DONE.search(line) and not _NOT_DONE.search(line)
        for line in (reply or "").replace("*", "").splitlines()
    )


# Pertanyaan konfirmasi hapus transaksi yang dikarang LLM; server tidak tahu, jadi "ya" sesudahnya tidak berlaku.
_DELETE_QUESTION = re.compile(r"(?i)\b(?:yakin|konfirmasi)\b")
_DELETE_WORD = re.compile(r"(?i)\b(?:meng|di)?hapus(?:nya)?\b")
_DELETE_OTHER = re.compile(
    r"(?i)\b(?:meng)?hapus\s+(?:rekening|akun|dompet|budget|anggaran|kategori|pengingat|semua|seluruh|data)\b"
)


def asks_to_confirm_delete(reply: str | None) -> bool:
    """True bila balasan meminta user mengonfirmasi penghapusan transaksi."""
    text = (reply or "").replace("*", "")
    return bool(_DELETE_QUESTION.search(text) and _DELETE_WORD.search(text) and not _DELETE_OTHER.search(text))


# ── Pencatatan ────────────────────────────────────────────────────────────────
# "Catatan tersimpan: parkir" tanpa satu tool pun yang sukses.

_SAVE_DONE = re.compile(
    r"(?i)\bcatatan\s+(?:sudah\s+|telah\s+|berhasil\s+)?(?:tersimpan|disimpan)\b"
    r"|\b(?:sudah|telah|udah|berhasil)\s+(?:berhasil\s+|saya\s+|aku\s+)?(?:di|ter|ku)?(?:catat|simpan)\b"
    r"|\b(?:transaksi|pengeluaran|pemasukan)\s+(?:dicatat|tercatat|tersimpan)\b"
    r"|^\W*(?:oke|ok|siap|sip|baik)\W+(?:dicatat|kucatat|tercatat)\b"
)

UNBACKED_SAVE_REPLY = (
    "Maaf, belum ada yang tercatat barusan. "
    "Coba ulangi dengan nominal dan rekeningnya, contoh: _'parkir 5rb pakai kas'_."
)


def is_save_claim(reply: str | None) -> bool:
    """True bila balasan menyatakan sesuatu sudah dicatat/disimpan.

    Pemanggil wajib memastikan tidak ada tool apa pun yang sukses di giliran ini.
    """
    return any(
        (claim := _SAVE_DONE.search(sentence))
        and not _NOT_DONE.search(sentence, 0, claim.end())  # "..., bukan cash" sesudahnya bukan penyangkalan
        and not sentence.endswith("?")
        for sentence in re.split(r"(?<=[.!?])\s+|\n", (reply or "").replace("*", ""))
    )


# ── Perubahan ─────────────────────────────────────────────────────────────────
# LLM kadang meniru template "*Pengeluaran Diperbarui*" dari riwayat chat tanpa memanggil tool.

_UPDATE_VERB = r"(?:di|ku)?(?:perbarui|ubah|koreksi)"
_UPDATE_DONE = re.compile(
    rf"(?i)\b{_FINANCE_NOUN}\b[^.\n]{{0,60}}?\b(?:(?:sudah|telah|udah|berhasil)\s+{_UPDATE_VERB}|diperbarui)\b"
    rf"|\b(?:sudah|telah|udah|berhasil)\s+(?:saya|aku)\s+{_UPDATE_VERB}\b"
)

UNBACKED_UPDATE_REPLY = (
    "Maaf, transaksinya belum berubah. "
    "Coba sebutkan transaksi dan nominal barunya, contoh: _'ubah transaksi roti jadi 16rb'_."
)


def is_update_claim(reply: str | None) -> bool:
    """True bila balasan menyatakan transaksi/budget sudah diubah.

    Pemanggil wajib memastikan tidak ada tool pengubah yang sukses di giliran ini.
    """
    return any(
        (claim := _UPDATE_DONE.search(sentence))
        and not _NOT_DONE.search(sentence, 0, claim.end())
        and not sentence.endswith("?")
        for sentence in re.split(r"(?<=[.!?])\s+|\n", (reply or "").replace("*", ""))
    )


# ── Pengingat ─────────────────────────────────────────────────────────────────
# Bot hanya bisa mengirim pengingat jika reminder_create benar-benar sukses. Tanpa itu,
# "Pengingat diset" / "nanti aku ingatkan" adalah janji palsu: pesan tidak akan pernah terkirim.

_REMINDER_CUE = re.compile(
    r"(?i)\b(ingat\w*|inget\w*|kabari\w*|kabarin|pengingat|reminder|remind|alarm|jadwal\w*|"
    r"\d+\s*(menit|mnt|jam)\s*lagi|(besok|nanti)\s+(pagi|siang|sore|malam|jam))\b"
)

_REMINDER_CLAIM = re.compile(
    r"(?i)("
    r"\b(pengingat|reminder|alarm|jadwal)\b[^.\n]{0,40}?"
    r"\b(diset|disetel|dipasang|dibuat|tersimpan|disimpan|diaktifkan|aktif|berhasil|sudah|siap|terpasang)\b"
    r"|\b(akan|nanti|bakal|pasti)\s+(aku|saya|ku|kami|bot)?\s*"
    r"(ingatkan|ingetin|ingatin|kabari|kabarin|beritahu|kasih tahu)\b"
    r"|\b(aku|saya)\s+(akan\s+)?(ingatkan|ingetin|ingatin|kabari|kabarin)\s+(kamu|kak|kakak|anda|lagi|nanti|\d)"
    r"|\bkuingatkan\b"
    r"|\b(sudah|telah|udah)\s+(saya\s+|aku\s+|ku)?(buat|bikin|set|pasang|jadwal)(kan|in)?\s+(pengingat|reminder|alarm)"
    r")"
)

UNBACKED_REMINDER_NOTE = (
    "⚠️ *Catatan:* pengingat yang disebut di atas *belum tersimpan* dan tidak akan terkirim. "
    "Kirim ulang, contoh: _'ingetin makan 5 menit lagi'_ atau `!pengingat 5m makan`."
)

UNBACKED_REMINDER_REPLY = (
    "Maaf, pengingatnya belum tersimpan, jadi tidak akan terkirim. "
    "Coba ulangi dengan jelas, contoh: _'ingetin makan 5 menit lagi'_, "
    "atau pakai perintah `!pengingat 5m makan`."
)


def is_unbacked_reminder_claim(user_text: str | None, reply: str | None) -> bool:
    """True bila user meminta pengingat/berwaktu dan balasan menjanjikan pengingat.

    Pemanggil wajib memastikan tidak ada reminder_create yang sukses di giliran ini.
    """
    if not user_text or not reply:
        return False
    return bool(_REMINDER_CUE.search(user_text) and _REMINDER_CLAIM.search(reply))
