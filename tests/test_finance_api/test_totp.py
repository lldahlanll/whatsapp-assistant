"""Kode authenticator sesuai RFC 6238, dan perintah pembuat rahasianya."""

import io
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest

from whatsapp_platform.finance_api import manage
from whatsapp_platform.finance_api.totp import (
    InvalidSecretError,
    code_at,
    decode_secret,
    matching_step,
    new_secret,
    provisioning_uri,
    time_step,
)

# Kunci contoh RFC 6238 lampiran B (SHA-1), dalam base32.
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # noqa: S105 - kunci publik dari RFC


@pytest.mark.parametrize(
    ("unix", "code"),
    [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037")],
)
def test_rfc_6238_vectors(unix: int, code: str) -> None:
    moment = datetime.fromtimestamp(unix, UTC)
    assert code_at(decode_secret(RFC_SECRET), time_step(moment)) == code
    assert matching_step(decode_secret(RFC_SECRET), code, moment) == time_step(moment)


def test_window_is_one_step_each_way() -> None:
    key = decode_secret(RFC_SECRET)
    moment = datetime.fromtimestamp(1234567890, UTC)
    now = time_step(moment)
    for offset in (-1, 0, 1):
        assert matching_step(key, code_at(key, now + offset), moment) == now + offset
    for offset in (-2, 2):
        assert matching_step(key, code_at(key, now + offset), moment) is None


def test_new_secret_is_160_bits_and_unique() -> None:
    secret = new_secret()
    assert len(secret) == 32
    assert len(decode_secret(secret)) == 20
    assert decode_secret(secret.lower()[:8] + " " + secret[8:]) == decode_secret(secret)
    assert new_secret() != secret


@pytest.mark.parametrize("secret", ["", "JBSWY3DP", "bukan base32!", "1" * 32])
def test_bad_secrets_are_refused(secret: str) -> None:
    with pytest.raises(InvalidSecretError):
        decode_secret(secret)


def test_provisioning_uri_has_no_phone_number() -> None:
    uri = urlparse(provisioning_uri(RFC_SECRET))
    assert (uri.scheme, uri.netloc, uri.path) == ("otpauth", "totp", "/Cashflow:pemilik")
    query = parse_qs(uri.query)
    assert query == {
        "secret": [RFC_SECRET],
        "issuer": ["Cashflow"],
        "algorithm": ["SHA1"],
        "digits": ["6"],
        "period": ["30"],
    }


def test_authenticator_command_prints_the_setting_after_a_valid_code() -> None:
    moment = datetime.fromtimestamp(1234567890, UTC)
    out = io.StringIO()
    answers = iter(["000000", "005924"])
    assert manage.setup_authenticator(lambda _: next(answers), out, lambda: moment, RFC_SECRET) == 0
    text = out.getvalue()
    assert "█" in text or "▀" in text  # QR di terminal
    assert "GEZD GNBV GY3T QOJQ" in text
    assert "Kode tidak cocok" in text
    assert text.rstrip().endswith(f"FINANCE_API_TOTP_SECRET={RFC_SECRET}")


def test_authenticator_command_gives_up_without_printing_the_setting() -> None:
    moment = datetime.fromtimestamp(1234567890, UTC)
    out = io.StringIO()
    assert manage.setup_authenticator(lambda _: "000000", out, lambda: moment, RFC_SECRET) == 1
    assert "FINANCE_API_TOTP_SECRET=" not in out.getvalue()
