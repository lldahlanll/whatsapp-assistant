"""Nama yang jelas menunjuk dompet, bank, atau rekening."""

import re

# Nama yang jelas dompet/bank: kemungkinan rekening user yang belum didaftarkan, bukan orang.
WALLET_NAME = re.compile(
    r"\b(?:bank|rekening|tabungan|dompet|kas|cash|tunai|e-?wallet|deposito|bca|bri|bni|bsi|btn|mandiri|cimb|niaga"
    r"|permata|danamon|ocbc|maybank|mega|jago|jenius|seabank|blu|neo|allo|superbank|gopay|ovo|dana|shopee\s?pay"
    r"|link\s?aja|flip|paypal)\b",
    re.IGNORECASE,
)
