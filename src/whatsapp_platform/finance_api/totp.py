"""Kode authenticator (TOTP, RFC 6238): SHA-1, 6 digit, 30 detik, seperti Google Authenticator."""

import base64
import binascii
import hashlib
import hmac
import secrets
import struct
from datetime import datetime
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
SECRET_BYTES = 20  # 160 bit, panjang yang disarankan RFC 4226
ISSUER = "Fluxa"  # nama aplikasi HP, tampil di daftar akun Google Authenticator


class InvalidSecretError(ValueError):
    """Rahasia bukan base32 atau terlalu pendek."""


def new_secret() -> str:
    """Rahasia base32 tanpa padding (32 huruf), siap diketik atau dipindai."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode().rstrip("=")


def decode_secret(secret: str) -> bytes:
    """Base32 seperti yang ditampilkan aplikasi authenticator: spasi dan huruf kecil boleh."""
    cleaned = secret.replace(" ", "").upper()
    try:
        key = base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))
    except (binascii.Error, ValueError) as exc:
        raise InvalidSecretError from exc
    if len(key) < SECRET_BYTES:
        raise InvalidSecretError
    return key


def time_step(moment: datetime) -> int:
    return int(moment.timestamp()) // STEP_SECONDS


def code_at(key: bytes, step: int) -> str:
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def matching_step(key: bytes, code: str, moment: datetime, window: int = 1) -> int | None:
    """Langkah waktu tempat ``code`` berlaku (± ``window`` langkah untuk jam HP yang meleset), atau None.

    Semua langkah dibandingkan, jadi lamanya tidak bergantung pada langkah mana yang cocok.
    """
    now = time_step(moment)
    found = None
    for step in range(now - window, now + window + 1):
        if hmac.compare_digest(code_at(key, step), code):
            found = step
    return found


def provisioning_uri(secret: str, account: str = "pemilik") -> str:
    """Alamat ``otpauth://`` untuk QR. Nomor pemilik sengaja tidak dimasukkan."""
    label = quote(f"{ISSUER}:{account}", safe=":")
    query = urlencode(
        {"secret": secret, "issuer": ISSUER, "algorithm": "SHA1", "digits": DIGITS, "period": STEP_SECONDS}
    )
    return f"otpauth://totp/{label}?{query}"
