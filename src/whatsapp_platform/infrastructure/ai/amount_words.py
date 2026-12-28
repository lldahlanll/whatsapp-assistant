"""Nominal rupiah yang ditulis dengan kata: "lima ribu", "dua juta lima ratus ribu", "sejuta"."""

_NUMBER = (
    r"(?:satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|sepuluh|sebelas|seratus|belas|puluh|ratus|setengah)"
)
_SCALE = r"(?:ribu|rebu|juta)"

# Satu rangkaian kata bilangan dihitung satu nominal; wajib ada ribu/juta agar "dua kopi" tidak ikut.
AMOUNT_WORDS = (
    rf"\b(?:seribu|sejuta|{_NUMBER}(?:\s+{_NUMBER})*\s+{_SCALE})"
    rf"(?:\s+(?:seribu|{_NUMBER}(?:\s+{_NUMBER})*\s+{_SCALE}))*\b"
)
