"""CLI backup harian: satu dump terverifikasi per jalan, dirotasi."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from whatsapp_platform.infrastructure.database.daily_backup import create_daily_backup, main


def test_daily_name_rotation_and_unrelated_files(seeded_url: str, tmp_path: Path) -> None:
    for name in ("session-20261211T020000Z.db", "catatan.txt", "whatsapp-pre-reset-20261210T020000Z.dump"):
        (tmp_path / name).touch()
    (tmp_path / "whatsapp-20261210T020005Z.dump").touch()

    backup = create_daily_backup(seeded_url, tmp_path, keep=1, now=datetime(2026, 12, 11, 2, 0, 5, tzinfo=UTC))

    assert backup.name == "whatsapp-20261211T020005Z.dump"
    assert {p.name for p in tmp_path.iterdir()} == {
        "whatsapp-20261211T020005Z.dump",
        "session-20261211T020000Z.db",
        "catatan.txt",
        "whatsapp-pre-reset-20261210T020000Z.dump",
    }


def test_keep_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="keep"):
        create_daily_backup("postgresql+asyncpg://x@127.0.0.1:1/x", tmp_path, keep=0)


def test_daily_cli_prints_path(
    seeded_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", seeded_url)
    assert main(["--dest", str(tmp_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert Path(lines[0]).is_file()


def test_daily_cli_prints_absolute_path_for_default_dest(
    seeded_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """backup_offsite.sh memberikan path ini ke `docker cp`, yang tidak mengenal WORKDIR."""
    monkeypatch.setenv("DATABASE_URL", seeded_url)
    monkeypatch.chdir(tmp_path)
    assert main([]) == 0
    path = Path(capsys.readouterr().out.strip())
    assert path.is_absolute()
    assert path.parent == tmp_path / "storage" / "backups" / "daily"


def test_daily_cli_failure_exits_1_without_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://bot:rahasia@127.0.0.1:1/x")
    assert main(["--dest", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert "Backup gagal" in captured.err
    assert "rahasia" not in captured.err + captured.out


def test_daily_cli_rejects_non_postgres_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///./storage/session.db")
    assert main(["--dest", str(tmp_path)]) == 1
    assert "Backup gagal" in capsys.readouterr().err
