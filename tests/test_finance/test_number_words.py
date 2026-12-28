"""Nominal dengan kata menjadi angka."""

import pytest

from whatsapp_platform.features.finance.parser import number_words_to_digits


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("tujuh puluh lima ribu", "75000"),
        ("harusnya tujuh puluh empat ribu lima ratus ya", "harusnya 74500 ya"),
        ("seratus ribu", "100000"),
        ("sebelas ribu", "11000"),
        ("sepuluh ribu", "10000"),
        ("lima belas ribu", "15000"),
        ("dua ratus lima puluh ribu", "250000"),
        ("satu juta dua ratus ribu", "1200000"),
        ("seribu lima ratus", "1500"),
        ("sejuta", "1000000"),
        ("pake bca", "pake bca"),
        ("75 ribu", "75 ribu"),
        ("beli dua kopi", "beli dua kopi"),
    ],
)
def test_number_words(text: str, expected: str) -> None:
    assert number_words_to_digits(text) == expected
