"""Backup harian database bot (finance, chat, pengingat, memori AI).

Dijalankan dari dalam container oleh ``scripts/backup_offsite.sh``:

    python -m whatsapp_platform.infrastructure.database.daily_backup [--dest DIR] [--keep N]

Path backup yang dibuat dicetak ke stdout, agar skrip host bisa menyalinnya ke luar server.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from whatsapp_platform.infrastructure.database.pg_backup import (
    FILE_PREFIX,
    TIMESTAMP_PATTERN,
    BackupError,
    dump_database,
    rotate,
)

DEFAULT_KEEP = 14
DEFAULT_DEST = Path("storage/backups/daily")


def create_daily_backup(
    database_url: str, dest_dir: Path, keep: int = DEFAULT_KEEP, now: datetime | None = None
) -> Path:
    """Buat satu backup di ``dest_dir`` dan sisakan ``keep`` yang terbaru."""
    if keep < 1:
        raise ValueError("keep minimal 1")
    timestamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = dest_dir / f"{FILE_PREFIX}-{timestamp}.dump"
    dump_database(database_url, dest)
    rotate(dest_dir, re.compile(rf"{FILE_PREFIX}-{TIMESTAMP_PATTERN}\.dump"), keep)
    return dest


def main(argv: Sequence[str] | None = None) -> int:
    from whatsapp_platform.infrastructure.config.settings import Settings

    parser = argparse.ArgumentParser(description="Backup harian database PostgreSQL.")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help=f"Folder tujuan (default: {DEFAULT_DEST}).")
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP, help="Jumlah backup yang disimpan.")
    args = parser.parse_args(argv)

    try:
        print(create_daily_backup(Settings().database_url, args.dest.resolve(), keep=args.keep))
    except (BackupError, ValueError, OSError) as exc:
        print(f"Backup gagal: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
