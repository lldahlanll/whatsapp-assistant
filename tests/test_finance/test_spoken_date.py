"""Tanggal yang ditulis dalam balasan."""

from datetime import date

import pytest

from whatsapp_platform.features.finance.spoken_date import find_spoken_date

TODAY = date(2026, 3, 10)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("hari ini", date(2026, 3, 10)),
        ("kemarin", date(2026, 3, 9)),
        ("kemarin lusa", date(2026, 3, 8)),
        ("20 desember", date(2025, 12, 20)),
        ("1 maret", date(2026, 3, 1)),
        ("29 februari", date(2024, 2, 29)),
        ("tgl 5", date(2026, 3, 5)),
        ("tanggal 31", date(2026, 1, 31)),
        ("tanggalnya 11", date(2026, 2, 11)),
        ("5/1/26", date(2026, 1, 5)),
        ("11 maret 2026", None),
        ("30 februari", None),
        ("tanggal 45", None),
    ],
)
def test_dates(text: str, expected: date | None) -> None:
    assert find_spoken_date(text, TODAY)[:2] == (True, expected)


@pytest.mark.parametrize("text", ["ya", "totalnya 20rb", "74.500", "tanggal 20rb", "pake bca"])
def test_not_a_date(text: str) -> None:
    assert find_spoken_date(text, TODAY) == (False, None, text)
