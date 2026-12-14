"""Tipe kolom bersama: waktu selalu UTC, teks selalu aman disimpan di PostgreSQL."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, String, Text
from sqlalchemy.types import TypeDecorator


def to_utc(value: datetime) -> datetime:
    """Datetime tanpa zona dianggap UTC (konvensi project)."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """``TIMESTAMPTZ`` yang menerima datetime naive/aware dan selalu mengembalikan UTC aware."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        return None if value is None else to_utc(value)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return None if value is None else to_utc(value)


def _strip_nul(value: str) -> str:
    # PostgreSQL menolak karakter NUL di kolom teks.
    return value.replace("\x00", "")


class SafeText(TypeDecorator[str]):
    """``TEXT`` tanpa karakter NUL."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:
        return None if value is None else _strip_nul(value)


class SafeString(TypeDecorator[str]):
    """``VARCHAR(n)`` tanpa karakter NUL.

    ``truncate=True`` hanya untuk teks tampilan dari luar (mis. nama profil WhatsApp); kolom lain
    sengaja dibiarkan gagal jika kepanjangan, supaya data tidak terpotong diam-diam.
    """

    impl = String
    cache_ok = True

    def __init__(self, length: int, truncate: bool = False) -> None:
        super().__init__(length)
        self.length = length
        self.truncate = truncate

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:
        if value is None:
            return None
        clean = _strip_nul(value)
        return clean[: self.length] if self.truncate else clean
