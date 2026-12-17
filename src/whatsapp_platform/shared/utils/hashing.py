"""Hash untuk token dan kode sekali pakai: database hanya menyimpan hasilnya."""

import hashlib


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
