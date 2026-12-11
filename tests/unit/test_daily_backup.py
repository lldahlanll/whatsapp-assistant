"""Backup harian SQLite: salinan konsisten, terverifikasi, dan dirotasi per database."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from whatsapp_platform.infrastructure.database import daily_backup
from whatsapp_platform.infrastructure.database.daily_backup import BackupError, create_daily_backup, main


def _make_db(path: Path, rows: int = 3) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [(f"row{i}",) for i in range(rows)])
    conn.commit()
    conn.close()


def _count(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    finally:
        conn.close()


def test_backup_contains_data_still_in_wal(tmp_path: Path):
    db = tmp_path / "session.db"
    _make_db(db, rows=0)
    writer = sqlite3.connect(db)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")  # data tetap di file -wal, belum masuk file utama
    writer.executemany("INSERT INTO t (v) VALUES (?)", [("a",), ("b",)])
    writer.commit()
    try:
        [backup] = create_daily_backup([db], tmp_path / "out", keep=7)
    finally:
        writer.close()

    assert _count(backup) == 2
    assert not Path(f"{backup}-wal").exists()


def test_backup_name_uses_stem_and_timestamp(tmp_path: Path):
    db = tmp_path / "session.db"
    _make_db(db)
    now = datetime(2026, 12, 11, 2, 0, 5, tzinfo=UTC)

    [backup] = create_daily_backup([db], tmp_path / "out", keep=7, now=now)

    assert backup.name == "session-20261211T020005Z.db"
    assert backup.parent == tmp_path / "out"


def test_rotation_keeps_newest_per_database(tmp_path: Path):
    session = tmp_path / "session.db"
    ai = tmp_path / "ai_data.db"
    _make_db(session)
    _make_db(ai)
    out = tmp_path / "out"

    for day in range(1, 6):
        create_daily_backup([session, ai], out, keep=3, now=datetime(2026, 12, day, tzinfo=UTC))

    session_backups = sorted(p.name for p in out.glob("session-*.db"))
    ai_backups = sorted(p.name for p in out.glob("ai_data-*.db"))
    assert session_backups == [f"session-202612{d:02d}T000000Z.db" for d in (3, 4, 5)]
    assert ai_backups == [f"ai_data-202612{d:02d}T000000Z.db" for d in (3, 4, 5)]


def test_rotation_leaves_unrelated_files_alone(tmp_path: Path):
    db = tmp_path / "session.db"
    _make_db(db)
    out = tmp_path / "out"
    out.mkdir()
    keep_me = out / "session-manual-copy.txt"
    keep_me.write_text("x")

    for day in range(1, 4):
        create_daily_backup([db], out, keep=1, now=datetime(2026, 12, day, tzinfo=UTC))

    assert keep_me.exists()
    assert [p.name for p in out.glob("session-*.db")] == ["session-20261203T000000Z.db"]


def test_missing_database_is_skipped(tmp_path: Path):
    db = tmp_path / "session.db"
    _make_db(db)

    backups = create_daily_backup([db, tmp_path / "belum-ada.db"], tmp_path / "out", keep=7)

    assert [b.name.split("-")[0] for b in backups] == ["session"]


def test_failed_integrity_check_raises_and_leaves_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = tmp_path / "session.db"
    _make_db(db)
    out = tmp_path / "out"
    monkeypatch.setattr(daily_backup, "_integrity_ok", lambda path: False)

    with pytest.raises(BackupError):
        create_daily_backup([db], out, keep=7)

    assert list(out.iterdir()) == []


def test_keep_must_be_positive(tmp_path: Path):
    db = tmp_path / "session.db"
    _make_db(db)

    with pytest.raises(ValueError):
        create_daily_backup([db], tmp_path / "out", keep=0)


def test_cli_prints_one_path_per_backup(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    session = tmp_path / "session.db"
    ai = tmp_path / "ai_data.db"
    _make_db(session)
    _make_db(ai)
    out = tmp_path / "out"

    code = main(["--db", str(session), "--db", str(ai), "--dest", str(out), "--keep", "5"])

    printed = capsys.readouterr().out.split()
    assert code == 0
    assert len(printed) == 2
    assert all(Path(p).exists() and Path(p).parent == out for p in printed)


def test_cli_fails_when_no_database_found(tmp_path: Path):
    code = main(["--db", str(tmp_path / "tidak-ada.db"), "--dest", str(tmp_path / "out")])

    assert code == 1
