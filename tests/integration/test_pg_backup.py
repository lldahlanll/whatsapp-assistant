"""Backup PostgreSQL: bisa dipulihkan, gagal dengan jelas, dan tidak membocorkan password."""

import asyncio
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.pg import restore_dump, run_sql
from whatsapp_platform.infrastructure.database.pg_backup import (
    BackupError,
    backup_before_migration,
    dump_database,
    pg_command,
    snapshot_database,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _set_revision(url: str, revision: str) -> None:
    asyncio.run(run_sql(url, "CREATE TABLE alembic_version (version_num varchar(32))"))
    asyncio.run(run_sql(url, "INSERT INTO alembic_version VALUES (:v)", {"v": revision}))


def _head_revision() -> str:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head is not None
    return head


def test_password_is_decoded_into_env_and_never_in_args() -> None:
    args, env = pg_command("pg_dump", "postgresql+asyncpg://bot:p%40ss%3A%2F%25@db:5433/whatsapp")
    assert env["PGPASSWORD"] == "p@ss:/%"
    assert not any("p@ss" in a or "p%40ss" in a for a in args)
    joined = " ".join(args)
    for expected in ("pg_dump", "db", "5433", "bot", "whatsapp"):
        assert expected in joined


def test_dump_restores_into_empty_database(seeded_url: str, empty_pg_url: str, tmp_path: Path) -> None:
    dest = tmp_path / "x.dump"
    dump_database(seeded_url, dest)

    restore_dump(dest, empty_pg_url)

    rows = asyncio.run(run_sql(empty_pg_url, "SELECT string_agg(id || '=' || v, ',' ORDER BY id) FROM t"))
    assert rows == "1=satu,2=dua"
    assert dest.stat().st_mode & 0o777 == 0o600


def test_failed_dump_raises_and_leaves_no_file(tmp_path: Path) -> None:
    with pytest.raises(BackupError) as exc:
        dump_database("postgresql+asyncpg://bot:rahasia@127.0.0.1:1/x", tmp_path / "x.dump")
    assert list(tmp_path.iterdir()) == []
    assert "rahasia" not in str(exc.value)


def test_missing_pg_dump_is_a_backup_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PG_CLIENT_PREFIX", "/tidak/ada/perintah")
    with pytest.raises(BackupError, match="pg_dump"):
        dump_database("postgresql+asyncpg://bot@127.0.0.1:1/x", tmp_path / "x.dump")
    assert list(tmp_path.iterdir()) == []


def test_snapshot_name_and_rotation(seeded_url: str, tmp_path: Path) -> None:
    created = [snapshot_database(seeded_url, tmp_path, "pre-reset", keep=2) for _ in range(3)]

    left = sorted((tmp_path / "snapshots").iterdir())
    assert left == sorted(created[1:])
    assert all(p.name.startswith("whatsapp-pre-reset-") and p.suffix == ".dump" for p in left)


def test_pre_migration_backup_skips_empty_database(empty_pg_url: str, tmp_path: Path) -> None:
    assert backup_before_migration(empty_pg_url, PROJECT_ROOT, tmp_path) is None
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Project kecil dengan dua revisi: old -> new."""
    root = tmp_path_factory.mktemp("project")
    versions = root / "alembic" / "versions"
    versions.mkdir(parents=True)
    (root / "alembic.ini").write_text("[alembic]\nscript_location = alembic\n")
    for revision, down in (("old", None), ("new", "old")):
        (versions / f"{revision}.py").write_text(f"revision = {revision!r}\ndown_revision = {down!r}\n")
    return root


def test_database_newer_than_image_is_refused_without_backup(seeded_url: str, project: Path, tmp_path: Path) -> None:
    """Setelah rollback image, restart berulang tidak boleh menggeser backup pra-migrasi dari rotasi."""
    _set_revision(seeded_url, "dari-masa-depan")
    before = tmp_path / "whatsapp-old-20200101T000000Z.dump"
    before.touch()
    for _ in range(2):
        with pytest.raises(BackupError, match=r"dari-masa-depan.*lebih baru"):
            backup_before_migration(seeded_url, project, tmp_path)
    assert list(tmp_path.iterdir()) == [before]


def test_pre_migration_backup_when_revision_is_behind(seeded_url: str, project: Path, tmp_path: Path) -> None:
    _set_revision(seeded_url, "old")
    backup = backup_before_migration(seeded_url, project, tmp_path)
    assert backup is not None
    assert backup.parent == tmp_path
    assert backup.name.startswith("whatsapp-old-")


def test_pre_migration_backup_of_database_without_alembic_version(seeded_url: str, tmp_path: Path) -> None:
    backup = backup_before_migration(seeded_url, PROJECT_ROOT, tmp_path)
    assert backup is not None
    assert backup.name.startswith("whatsapp-base-")


def test_pre_migration_backup_skipped_at_head(seeded_url: str, tmp_path: Path) -> None:
    _set_revision(seeded_url, _head_revision())
    assert backup_before_migration(seeded_url, PROJECT_ROOT, tmp_path) is None


def test_pre_migration_backup_keeps_newest_five(seeded_url: str, project: Path, tmp_path: Path) -> None:
    _set_revision(seeded_url, "old")
    # Revisi "zzz" terurut setelah "old" menurut nama, padahal lebih tua.
    for day in range(1, 6):
        (tmp_path / f"whatsapp-zzz-2020010{day}T000000Z.dump").touch()
    backup = backup_before_migration(seeded_url, project, tmp_path)
    names = {p.name for p in tmp_path.iterdir()}
    assert backup is not None and backup.name in names
    assert len(names) == 5
    assert "whatsapp-zzz-20200101T000000Z.dump" not in names


def test_unreachable_database_aborts_migration_backup(tmp_path: Path) -> None:
    with pytest.raises(BackupError):
        backup_before_migration("postgresql+asyncpg://bot:rahasia@127.0.0.1:1/x", PROJECT_ROOT, tmp_path)
