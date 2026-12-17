"""Pengaturan API keuangan. Sengaja terpisah dari Settings bot, jadi tidak memuat API key AI."""

from typing import Annotated

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from whatsapp_platform.finance_api.totp import InvalidSecretError, decode_secret
from whatsapp_platform.infrastructure.database.base import ensure_postgres_url

ENV_PREFIX = "FINANCE_API_"
DATABASE_USER = "finance_reader"


class FinanceApiSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore", hide_input_in_errors=True)

    database_url: SecretStr
    owner_jid: Annotated[str, Field(pattern=r"^[0-9]{5,20}@(s\.whatsapp\.net|lid)$")]
    # Nomor untuk login aplikasi: angka saja dengan kode negara (owner_jid bisa berupa @lid, bukan nomor).
    owner_phone: Annotated[str, Field(pattern=r"^[1-9][0-9]{7,14}$")]
    # Rahasia authenticator (base32), dari `python -m whatsapp_platform.finance_api.manage authenticator`.
    totp_secret: SecretStr

    @field_validator("database_url")
    @classmethod
    def _read_only_account(cls, value: SecretStr) -> SecretStr:
        url = value.get_secret_value()
        try:
            ensure_postgres_url(url)
            user = make_url(url).username
        except ArgumentError:
            user = None
        if user != DATABASE_USER:
            raise ValueError(f"harus memakai akun {DATABASE_USER}")
        return value

    @field_validator("totp_secret")
    @classmethod
    def _valid_totp_secret(cls, value: SecretStr) -> SecretStr:
        try:
            decode_secret(value.get_secret_value())
        except InvalidSecretError:
            raise ValueError("bukan rahasia authenticator yang sah") from None
        return value

    @property
    def totp_key(self) -> bytes:
        return decode_secret(self.totp_secret.get_secret_value())


def load_settings() -> FinanceApiSettings:
    """Baca pengaturan dari environment. Galat hanya menyebut nama variabel, tidak isinya."""
    try:
        return FinanceApiSettings()  # type: ignore[call-arg]
    except ValidationError as exc:
        names = sorted({f"{ENV_PREFIX}{str(error['loc'][0]).upper()}" for error in exc.errors()})
    raise SystemExit(
        f"Pengaturan API keuangan kosong atau salah format: {', '.join(names)}. Contoh ada di .env.finance-api.example."
    )
