"""Backup PostgreSQL dengan ``pg_dump`` (format custom, dipulihkan dengan ``pg_restore``).

Dipakai untuk tiga hal: backup harian, backup sebelum migrasi Alembic, dan snapshot sebelum
operasi yang tidak bisa dibatalkan (reset data finance). Setiap arsip diperiksa dengan
``pg_restore --list`` sebelum diberi nama akhir, jadi file ``*.dump`` selalu utuh.

Semua fungsi sinkron; dari kode async panggil lewat ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import asyncpg  # type: ignore[import-untyped]
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import URL, make_url

FILE_PREFIX = "whatsapp"
TIMESTAMP_PATTERN = r"\d{8}T\d{6}(?:\d{6})?Z"
_CONNECT_TIMEOUT_SECONDS = 10


class BackupError(RuntimeError):
    """Backup gagal dibuat atau arsipnya tidak lolos pemeriksaan."""


def _parse_url(database_url: str) -> URL:
    try:
        url = make_url(database_url)
    except Exception:
        # Pesan asli bisa memuat URL beserta password.
        raise BackupError("DATABASE_URL tidak valid") from None
    if url.get_backend_name() != "postgresql" or not url.database:
        raise BackupError("DATABASE_URL harus berupa postgresql+asyncpg://user:password@host:port/database")
    return url


def pg_command(tool: str, database_url: str) -> tuple[list[str], dict[str, str]]:
    """Perintah alat PostgreSQL beserta env-nya. Password hanya ada di env, tidak di argumen.

    ``PG_CLIENT_PREFIX`` (mis. ``docker exec -i whatsapp-test-db``) hanya untuk test, saat alat
    versi 17 tidak terpasang di mesin.
    """
    url = _parse_url(database_url)
    args = [
        *shlex.split(os.environ.get("PG_CLIENT_PREFIX", "")),
        tool,
        f"--host={url.host or 'localhost'}",
        f"--port={url.port or 5432}",
        f"--dbname={url.database}",
        "--no-password",
    ]
    if url.username:
        args.append(f"--username={url.username}")
    env = {**os.environ, "PGCONNECT_TIMEOUT": str(_CONNECT_TIMEOUT_SECONDS)}
    if url.password:
        env["PGPASSWORD"] = str(url.password)
    return args, env


def _verify(archive: Path) -> None:
    prefix = shlex.split(os.environ.get("PG_CLIENT_PREFIX", ""))
    with archive.open("rb") as src:
        result = subprocess.run(  # noqa: S603
            [*prefix, "pg_restore", "--list"], stdin=src, capture_output=True, text=True, check=False
        )
    entries = [line for line in result.stdout.splitlines() if line.strip() and not line.startswith(";")]
    if result.returncode != 0 or not entries:
        raise BackupError(f"Arsip backup tidak lolos pemeriksaan pg_restore: {result.stderr.strip()}")


def dump_database(database_url: str, dest: Path) -> None:
    """Buat arsip ``pg_dump`` yang sudah diperiksa di ``dest``. Gagal = BackupError tanpa file sisa."""
    args, env = pg_command("pg_dump", database_url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    try:
        with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as out:
            result = subprocess.run(  # noqa: S603
                [*args, "--format=custom", "--no-owner", "--no-privileges"],
                stdout=out,
                stderr=subprocess.PIPE,
                env=env,
                check=False,
            )
        if result.returncode != 0:
            raise BackupError(f"pg_dump gagal: {result.stderr.decode(errors='replace').strip()}")
        _verify(partial)
        partial.replace(dest)
    except OSError as exc:
        raise BackupError(f"Tidak bisa menjalankan pg_dump atau menulis backup: {exc}") from exc
    finally:
        partial.unlink(missing_ok=True)


def rotate(dest_dir: Path, pattern: re.Pattern[str], keep: int) -> None:
    """Sisakan ``keep`` file terbaru yang namanya cocok. Umur dibaca dari timestamp di nama."""

    def age(path: Path) -> str:
        return re.findall(TIMESTAMP_PATTERN, path.name)[-1]

    backups = sorted((p for p in dest_dir.iterdir() if pattern.fullmatch(p.name)), key=age)
    for old in backups[:-keep] if keep > 0 else []:
        old.unlink()


def snapshot_database(database_url: str, backup_root: Path, reason: str, keep: int = 10) -> Path:
    """Backup sebelum operasi yang tidak bisa dibatalkan, di ``<backup_root>/snapshots/``.

    Exception dilempar jika gagal agar operasinya dibatalkan.
    """
    safe_reason = re.sub(r"[^A-Za-z0-9_-]", "-", reason) or "snapshot"
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    dest = backup_root / "snapshots" / f"{FILE_PREFIX}-{safe_reason}-{timestamp}.dump"
    dump_database(database_url, dest)
    rotate(dest.parent, re.compile(rf"{FILE_PREFIX}-.+-{TIMESTAMP_PATTERN}\.dump"), keep)
    return dest


async def _current_revisions(database_url: str) -> set[str] | None:
    """Revisi Alembic saat ini; set kosong = berisi tanpa catatan revisi, None = database kosong."""
    url = _parse_url(database_url)
    conn = await asyncpg.connect(
        host=url.host or "localhost",
        port=url.port or 5432,
        user=url.username,
        password=str(url.password) if url.password else None,
        database=url.database,
        timeout=_CONNECT_TIMEOUT_SECONDS,
    )
    try:
        tables = {r["tablename"] for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
        if not tables - {"alembic_version"}:
            return None
        if "alembic_version" not in tables:
            return set()
        return {r["version_num"] for r in await conn.fetch("SELECT version_num FROM alembic_version")}
    finally:
        await conn.close()


def _migration_scripts(project_root: Path) -> ScriptDirectory:
    config = Config(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "alembic"))
    return ScriptDirectory.from_config(config)


def backup_before_migration(
    database_url: str, project_root: Path, backup_root: Path, keep: int = 5
) -> Path | None:
    """Backup jika database berisi dan masih ada migrasi tertunda. None = tidak perlu backup.

    BackupError jika backup gagal atau skema database lebih baru dari versi bot ini.
    """
    try:
        current = asyncio.run(_current_revisions(database_url))
    except (OSError, TimeoutError, asyncpg.PostgresError) as exc:
        raise BackupError(f"Tidak bisa membaca database: {exc or type(exc).__name__}") from exc
    scripts = _migration_scripts(project_root)
    if current is None or current == set(scripts.get_heads()):
        return None
    if unknown := current - {script.revision for script in scripts.walk_revisions()}:
        # Terjadi setelah image di-rollback. Bot akan restart berulang; backup di sini hanya akan
        # menggeser backup pra-migrasi, yang justru dibutuhkan untuk memulihkan database.
        raise BackupError(
            f"Database memakai revisi {', '.join(sorted(unknown))} yang tidak dikenal, jadi lebih baru dari versi "
            "bot ini. Pulihkan backup sebelum migrasi (lihat DEPLOY.md) atau pasang kembali versi yang baru."
        )

    revision = "-".join(sorted(current)) or "base"
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_root / f"{FILE_PREFIX}-{revision}-{timestamp}.dump"
    dump_database(database_url, dest)
    rotate(backup_root, re.compile(rf"{FILE_PREFIX}-.+-{TIMESTAMP_PATTERN}\.dump"), keep)
    return dest
