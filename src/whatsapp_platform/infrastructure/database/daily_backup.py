"""Backup harian database SQLite (data finance, chat, memori AI).

Membuat salinan konsisten via SQLite backup API (aman saat bot sedang menulis, mode WAL),
memverifikasinya dengan ``PRAGMA integrity_check``, lalu merotasi agar hanya ``keep`` backup
terbaru per database yang tersisa.

Dijalankan dari dalam container oleh ``scripts/backup_offsite.sh``:

    python -m whatsapp_platform.infrastructure.database.daily_backup [--dest DIR] [--keep N]

Setiap path backup yang dibuat dicetak satu per baris ke stdout, agar skrip host bisa
menyalinnya ke luar server.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_KEEP = 14
_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_TIMESTAMP_PATTERN = r"\d{8}T\d{6}Z"


class BackupError(RuntimeError):
    """Backup gagal dibuat atau hasilnya tidak lolos pemeriksaan integritas."""


def _integrity_ok(path: Path) -> bool:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()


def _copy(db_path: Path, dest: Path) -> None:
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
        # Header hasil backup ikut menandai mode WAL; ubah ke DELETE agar backup berupa satu file utuh.
        dst.execute("PRAGMA journal_mode=DELETE")
    finally:
        dst.close()
        src.close()


def _rotate(dest_dir: Path, stem: str, keep: int) -> None:
    pattern = re.compile(rf"{re.escape(stem)}-{_TIMESTAMP_PATTERN}\.db")
    # Nama memuat timestamp UTC berformat tetap, jadi urutan nama = urutan waktu.
    backups = sorted(p for p in dest_dir.iterdir() if pattern.fullmatch(p.name))
    for old in backups[:-keep]:
        old.unlink()


def create_daily_backup(
    db_paths: Iterable[Path], dest_dir: Path, keep: int = DEFAULT_KEEP, now: datetime | None = None
) -> list[Path]:
    """Backup setiap database yang ada ke ``dest_dir``. Database yang belum ada dilewati."""
    if keep < 1:
        raise ValueError("keep minimal 1")
    timestamp = (now or datetime.now(UTC)).astimezone(UTC).strftime(_TIMESTAMP_FORMAT)
    dest_dir.mkdir(parents=True, exist_ok=True)

    created: list[Path] = []
    for db_path in db_paths:
        if not db_path.is_file():
            continue
        final = dest_dir / f"{db_path.stem}-{timestamp}.db"
        partial = final.with_name(final.name + ".partial")
        try:
            _copy(db_path, partial)
            if not _integrity_ok(partial):
                raise BackupError(f"Backup {db_path} gagal integrity_check")
        except (sqlite3.Error, BackupError) as exc:
            partial.unlink(missing_ok=True)
            if isinstance(exc, BackupError):
                raise
            raise BackupError(f"Backup {db_path} gagal: {exc}") from exc
        partial.replace(final)
        _rotate(dest_dir, db_path.stem, keep)
        created.append(final)
    return created


def _default_db_paths() -> list[Path]:
    from whatsapp_platform.infrastructure.config.settings import Settings
    from whatsapp_platform.infrastructure.database.migration_backup import sqlite_path_from_url

    settings = Settings()
    base = Path.cwd()
    paths = []
    main_db = sqlite_path_from_url(settings.database_url, base)
    if main_db is not None:
        paths.append(main_db)
    ai_db = Path(settings.ai_database_path)
    paths.append(ai_db if ai_db.is_absolute() else base / ai_db)
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backup harian database SQLite.")
    parser.add_argument("--db", action="append", type=Path, help="Database yang dibackup (default: dari Settings).")
    parser.add_argument("--dest", type=Path, help="Folder tujuan (default: <folder_db>/backups/daily).")
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP, help="Jumlah backup per database yang disimpan.")
    args = parser.parse_args(argv)

    db_paths: list[Path] = args.db or _default_db_paths()
    dest: Path = args.dest or (db_paths[0].parent / "backups" / "daily")
    try:
        created = create_daily_backup(db_paths, dest, keep=args.keep)
    except (BackupError, ValueError, OSError) as exc:
        print(f"Backup gagal: {exc}", file=sys.stderr)
        return 1
    if not created:
        print("Tidak ada database yang ditemukan untuk dibackup.", file=sys.stderr)
        return 1
    for path in created:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
