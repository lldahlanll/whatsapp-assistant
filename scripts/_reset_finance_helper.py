#!/usr/bin/env python3
"""Helper reset_finance.sh: hapus data finance di dalam container.

Disalin sementara ke container oleh reset_finance.sh; jangan dijalankan langsung.
Urutannya: backup, lalu hapus semua tabel dalam satu transaksi. Galat apa pun membatalkan semuanya.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from sqlalchemy import text

from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory
from whatsapp_platform.infrastructure.database.pg_backup import snapshot_database

TABLES = ("finance_transactions", "finance_budgets", "finance_accounts", "finance_categories")
_FILTER = "WHERE (CAST(:owner AS text) IS NULL OR owner_jid = :owner)"


async def reset(database_url: str, owner: str | None, dry_run: bool, backup_root: Path) -> dict[str, int]:
    """Hapus data finance milik ``owner`` (None = semua). Kembalikan jumlah baris per tabel."""
    engine, _ = create_engine_and_session_factory(database_url)
    params = {"owner": owner}
    try:
        if not dry_run:
            path = await asyncio.to_thread(snapshot_database, database_url, backup_root, "pre-reset")
            print(f"💾 Backup sebelum reset: {path}")
        counts: dict[str, int] = {}
        async with engine.begin() as conn:
            if not dry_run:
                # Bot masih berjalan: tahan pencatatan baru sampai reset selesai.
                await conn.execute(text(f"LOCK TABLE {', '.join(TABLES)} IN EXCLUSIVE MODE"))
            for table in TABLES:  # nama tabel dari konstanta, bukan input
                if dry_run:
                    result = await conn.execute(text(f"SELECT count(*) FROM {table} {_FILTER}"), params)  # noqa: S608
                    counts[table] = int(result.scalar_one())
                else:
                    result = await conn.execute(text(f"DELETE FROM {table} {_FILTER}"), params)  # noqa: S608
                    counts[table] = result.rowcount
        return counts
    finally:
        await engine.dispose()


def main(argv: list[str]) -> int:
    owner = argv[0] if argv and argv[0] else None
    dry_run = len(argv) > 1 and argv[1] == "true"
    try:
        counts = asyncio.run(reset(Settings().database_url, owner, dry_run, Path("storage/backups")))
    except Exception as exc:  # noqa: BLE001
        print(f"❌ Reset dibatalkan, tidak ada data yang dihapus: {exc}", file=sys.stderr)
        return 1
    print("📊 Data yang akan dihapus:" if dry_run else "🗑️  Data yang dihapus:")
    for table, count in counts.items():
        print(f"   {table}: {count} baris")
    if dry_run:
        print("\n🔍 DRY RUN selesai — tidak ada yang dihapus.")
    else:
        print("\n✅ Reset selesai. Kategori default dibuat otomatis saat pertama kali digunakan.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
