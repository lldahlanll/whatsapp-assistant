"""Tanggal yang ditulis orang: "kemarin", "20 desember", "tgl 5", "20/12/2026"."""

from __future__ import annotations

import re
from datetime import date, timedelta

_MONTHS = ("jan", "feb", "mar", "apr", "mei", "jun", "jul", "agu", "sep", "okt", "nov", "des")
_MONTH_NAME = (
    r"(jan(?:uari)?|feb(?:ruari)?|mar(?:et)?|apr(?:il)?|mei|juni?|juli?|agu(?:stus)?|sep(?:tember)?|okt(?:ober)?"
    r"|nov(?:ember)?|des(?:ember)?)"
)
_RELATIVE = re.compile(r"\b(hari\s+ini|kemarin\s+lusa|kemarin|kemaren)\b", re.IGNORECASE)
_NAMED = re.compile(rf"\b(\d{{1,2}})\s+{_MONTH_NAME}\b(?:\s+(\d{{4}})\b)?", re.IGNORECASE)
_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_NUMERIC = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})\b")
_DAY_ONLY = re.compile(r"\b(?:tanggal|tgl)(?:nya)?\s+(\d{1,2})\b(?!\s*(?:rb|ribu|k|jt|juta)\b|[.,]\d)", re.IGNORECASE)


def _latest_past(day: int, month: int, today: date) -> date | None:
    """Tanpa tahun: kejadian terakhir yang sudah lewat. Lima tahun cukup untuk 29 Februari kecuali sekitar 2100."""
    for year in range(today.year, today.year - 5, -1):
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if found <= today:
            return found
    return None


def find_spoken_date(text: str, today: date) -> tuple[bool, date | None, str]:
    """(ada tanggal, tanggalnya, sisa teks). Tanggal None = disebut, tetapi mustahil atau belum terjadi."""
    if m := _RELATIVE.search(text):
        word = " ".join(m[1].lower().split())
        days = {"hari ini": 0, "kemarin lusa": 2}.get(word, 1)
        return True, today - timedelta(days=days), text[: m.start()] + " " + text[m.end() :]

    found: date | None = None
    try:
        if m := _ISO.search(text):
            found = date(int(m[1]), int(m[2]), int(m[3]))
        elif m := _NUMERIC.search(text):
            year = int(m[3])
            found = date(year + 2000 if year < 100 else year, int(m[2]), int(m[1]))
        elif m := _NAMED.search(text):
            month = _MONTHS.index(m[2].lower()[:3]) + 1
            found = date(int(m[3]), month, int(m[1])) if m[3] else _latest_past(int(m[1]), month, today)
        elif m := _DAY_ONLY.search(text):
            found = _latest_day(int(m[1]), today)
    except ValueError:
        found = None
    if m is None:
        return False, None, text
    rest = text[: m.start()] + " " + text[m.end() :]
    return True, found if found and found <= today else None, rest


def _latest_day(day: int, today: date) -> date | None:
    first = today.replace(day=1)
    for _ in range(3):  # tanggal 31 selalu ada dalam tiga bulan terakhir
        try:
            found = first.replace(day=day)
        except ValueError:
            found = None
        if found and found <= today:
            return found
        first = (first - timedelta(days=1)).replace(day=1)
    return None
