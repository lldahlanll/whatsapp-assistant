"""Pindahkan data SQLite lama (session.db dan ai_data.db) ke PostgreSQL, satu kali saja.

Semua tabel dipindah dalam satu transaksi, lalu dibaca lagi dari PostgreSQL dan dibandingkan nilai
demi nilai. Ada satu perbedaan saja = tidak ada yang tersimpan. File SQLite hanya dibaca.

Pemakaian (bot harus mati, skema sudah dibuat dengan `alembic upgrade head`):

    python -m whatsapp_platform.infrastructure.database.import_sqlite \
        --session-db session.db --ai-db ai_data.db --dry-run

Pesan galat hanya menyebut tabel, id, dan kolom. Isi pesan atau nominal tidak pernah ditampilkan.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, Column, Integer, Numeric, Table, func, insert, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from whatsapp_platform.infrastructure.database import models  # noqa: F401 - mengisi Base.metadata
from whatsapp_platform.infrastructure.database.base import (
    Base,
    DatabaseConfigError,
    create_engine_and_session_factory,
)
from whatsapp_platform.infrastructure.database.types import SafeString, SafeText, UTCDateTime, to_utc

SOURCE_REVISION = "i1a2b3c4d5e6"
# Nama tabel tujuan -> nama tabel di ai_data.db. Tabel lain berasal dari session.db dengan nama yang sama.
AI_TABLES = {
    "ai_chat_config": "chat_config",
    "ai_chat_context": "chat_context",
    "ai_user_memory": "user_memory",
}
# Tabel yang lahir setelah pindah ke PostgreSQL: tidak ada di SQLite, dan mulai kosong.
POSTGRES_ONLY_TABLES = frozenset(
    {
        "finance_api_devices",
        "finance_api_sessions",
        "finance_api_login_state",
        "finance_api_authenticator",
        "finance_api_pairings",
        "agent_jobs",
    }
)
_CENT = Decimal("0.01")
# SQLite menyimpan uang sebagai REAL; selisih sekecil ini hanya derau pembulatan, bukan nominal.
_FLOAT_NOISE = Decimal("0.001")

Row = dict[str, Any]
Rows = dict[tuple[Any, ...], Row]


class SqliteImportError(RuntimeError):
    """Pemindahan dibatalkan; database tujuan tidak berubah."""


def _convert(column: Column[Any], value: Any) -> Any:
    """Ubah nilai SQLite ke tipe kolom tujuan. ValueError berisi alasan tanpa menyebut nilainya."""
    if value is None:
        if not column.nullable:
            raise ValueError("kosong, padahal wajib diisi")
        return None
    kind = column.type
    if isinstance(kind, Boolean):
        if value not in (0, 1):
            raise ValueError("bukan 0/1")
        return bool(value)
    if isinstance(kind, UTCDateTime):
        try:
            return to_utc(datetime.fromisoformat(value))
        except (TypeError, ValueError):
            raise ValueError("bukan waktu yang sah") from None
    if isinstance(kind, Numeric):
        try:
            exact = Decimal(str(value))
            rounded = exact.quantize(_CENT)
        except InvalidOperation:
            raise ValueError("bukan angka yang sah") from None
        if abs(exact - rounded) > _FLOAT_NOISE:
            raise ValueError("punya lebih dari 2 angka desimal")
        return rounded
    if isinstance(kind, Integer):
        if not isinstance(value, int):
            raise ValueError("bukan bilangan bulat")
        return value
    if isinstance(kind, SafeString | SafeText):
        if not isinstance(value, str):
            raise ValueError("bukan teks")
        clean = value.replace("\x00", "")  # PostgreSQL tidak bisa menyimpan NUL
        if isinstance(kind, SafeString) and len(clean) > kind.length:
            raise ValueError(f"{len(clean)} karakter, batasnya {kind.length}")
        return clean
    raise ValueError(f"bertipe {kind!r} yang belum didukung pemindah data")


def _open_source(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise SqliteImportError(f"File sumber tidak ditemukan: {path}")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _source_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    return {row["name"] for row in rows}


def _check_revision(conn: sqlite3.Connection, path: Path) -> None:
    found = (
        [row[0] for row in conn.execute("SELECT version_num FROM alembic_version")]
        if "alembic_version" in _source_tables(conn)
        else []
    )
    if found != [SOURCE_REVISION]:
        raise SqliteImportError(
            f"Skema {path.name} harus revisi {SOURCE_REVISION}, ditemukan {', '.join(found) or 'tidak ada'}. "
            "Jalankan dulu versi bot SQLite terakhir agar skemanya diperbarui."
        )


def _read_source(conn: sqlite3.Connection, source_name: str, table: Table) -> Rows:
    """Baca satu tabel sumber, sudah dikonversi ke tipe tujuan, dengan kunci primary key."""
    if source_name not in _source_tables(conn):
        raise SqliteImportError(f"Tabel {source_name} tidak ada di file sumber")
    present = {row["name"] for row in conn.execute(f'PRAGMA table_info("{source_name}")')}
    wanted = {column.name for column in table.columns}
    if present != wanted:
        raise SqliteImportError(
            f"Kolom tabel {source_name} tidak sesuai; kurang: {sorted(wanted - present)}, "
            f"tidak dikenal: {sorted(present - wanted)}"
        )
    key_names = [column.name for column in table.primary_key.columns]
    rows: Rows = {}
    for raw in conn.execute(f'SELECT * FROM "{source_name}"'):  # noqa: S608 - nama dari metadata, bukan input
        row: Row = {}
        for column in table.columns:
            try:
                row[column.name] = _convert(column, raw[column.name])
            except ValueError as exc:
                label = ", ".join(str(raw[name]) for name in key_names)
                raise SqliteImportError(f"Tabel {table.name}, id {label}: kolom {column.name} {exc}") from None
        rows[tuple(row[name] for name in key_names)] = row
    return rows


def _imported_tables() -> list[Table]:
    return [table for table in Base.metadata.sorted_tables if table.name not in POSTGRES_ONLY_TABLES]


def _read_sources(session_db: Path, ai_db: Path) -> dict[str, Rows]:
    with closing(_open_source(session_db)) as session_conn, closing(_open_source(ai_db)) as ai_conn:
        try:
            _check_revision(session_conn, session_db)
            result: dict[str, Rows] = {}
            for table in _imported_tables():
                ai_name = AI_TABLES.get(table.name)
                conn = ai_conn if ai_name else session_conn
                result[table.name] = _read_source(conn, ai_name or table.name, table)

            known_session = set(Base.metadata.tables) - set(AI_TABLES) | {"alembic_version"}
            for path, conn, known in (
                (session_db, session_conn, known_session),
                (ai_db, ai_conn, set(AI_TABLES.values())),
            ):
                for name in sorted(_source_tables(conn) - known):
                    count = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]  # noqa: S608
                    print(f"Dilewati: tabel {name} di {path.name} ({count} baris) tidak dipakai bot")
            return result
        except sqlite3.Error as exc:
            raise SqliteImportError(f"File SQLite tidak bisa dibaca ({type(exc).__name__})") from None


async def _read_target(conn: AsyncConnection, table: Table) -> Rows:
    key_names = [column.name for column in table.primary_key.columns]
    rows = (dict(row) for row in (await conn.execute(select(table))).mappings())
    return {tuple(row[name] for name in key_names): row for row in rows}


def _compare(table: Table, expected: Rows, actual: Rows) -> None:
    if expected.keys() != actual.keys():
        raise SqliteImportError(
            f"Tabel {table.name}: jumlah atau id baris berbeda setelah dipindah ({len(expected)} != {len(actual)})"
        )
    for key, row in expected.items():
        for name, value in row.items():
            if actual[key][name] != value:
                label = ", ".join(map(str, key))
                raise SqliteImportError(f"Tabel {table.name}, id {label}: kolom {name} berbeda setelah dipindah")


async def _lock_empty_target(conn: AsyncConnection, tables: Sequence[Table]) -> None:
    existing = set((await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))).scalars())
    if missing := sorted({table.name for table in tables} - existing):
        raise SqliteImportError(
            f"Database tujuan belum punya tabel {', '.join(missing)}. Jalankan `alembic upgrade head` dulu."
        )
    names = ", ".join(f'"{table.name}"' for table in tables)
    await conn.execute(text(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE"))
    for table in tables:
        if (await conn.execute(select(func.count()).select_from(table))).scalar_one():
            raise SqliteImportError(f"Database tujuan sudah berisi data (tabel {table.name}); tidak ada yang diubah")


async def import_sqlite(
    session_db: Path, ai_db: Path, database_url: str, dry_run: bool = False
) -> dict[str, int]:
    """Pindahkan semua data dan kembalikan jumlah baris per tabel tujuan.

    ``dry_run`` menjalankan semua langkah termasuk pemeriksaan, lalu membatalkan transaksinya.
    """
    source = _read_sources(session_db, ai_db)
    tables = _imported_tables()
    engine, _ = create_engine_and_session_factory(database_url)
    step = "menyiapkan database tujuan"
    try:
        async with engine.connect() as conn:
            await _lock_empty_target(conn, tables)
            for table in tables:
                step = f"menulis tabel {table.name}"
                if rows := list(source[table.name].values()):
                    await conn.execute(insert(table), rows)
            for table in tables:
                step = f"memeriksa tabel {table.name}"
                _compare(table, source[table.name], await _read_target(conn, table))
            if dry_run:
                await conn.rollback()
            else:
                step = "menyimpan hasil"
                # setval tidak ikut rollback, jadi dijalankan hanya setelah semua pemeriksaan lulus.
                for name in ("ai_chat_context", "ai_user_memory"):
                    if ids := [key[0] for key in source[name]]:
                        sequence = func.pg_get_serial_sequence(name, "id")
                        await conn.execute(select(func.setval(sequence, max(ids))))
                await conn.commit()
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        # Galat driver memuat parameter SQL (isi pesan, nominal), jadi hanya jenisnya yang disebut.
        cause = getattr(exc, "orig", None) or exc
        raise SqliteImportError(f"Gagal {step} ({type(cause).__name__})") from None
    finally:
        await engine.dispose()
    return {table.name: len(source[table.name]) for table in tables}


def main(argv: Sequence[str] | None = None) -> int:
    from whatsapp_platform.infrastructure.config.settings import Settings

    parser = argparse.ArgumentParser(description="Pindahkan data SQLite lama ke PostgreSQL (DATABASE_URL).")
    parser.add_argument("--session-db", type=Path, required=True, help="Salinan session.db.")
    parser.add_argument("--ai-db", type=Path, required=True, help="Salinan ai_data.db.")
    parser.add_argument("--dry-run", action="store_true", help="Periksa semuanya tanpa menyimpan.")
    args = parser.parse_args(argv)

    try:
        counts = asyncio.run(import_sqlite(args.session_db, args.ai_db, Settings().database_url, args.dry_run))
    except (SqliteImportError, DatabaseConfigError) as exc:
        print(f"Pemindahan gagal, database tujuan tidak berubah: {exc}", file=sys.stderr)
        return 1
    for name, count in counts.items():
        print(f"{name:<24}{count:>8}")
    print("Uji coba berhasil, tidak ada yang ditulis." if args.dry_run else "Selesai, semua baris cocok.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
