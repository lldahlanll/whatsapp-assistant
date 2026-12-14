"""scripts/backup_offsite.sh: setiap file yang dibuat container harus sampai ke remote, atau skripnya gagal."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "backup_offsite.sh"

# `docker cp` membuat file tujuan; `rclone copy` menyalin yang cocok dengan --include.
DOCKER = """#!/usr/bin/env bash
case "$1" in
  inspect) echo true ;;
  exec) printf '%s\\n' $FAKE_FILES ;;
  cp) echo isi > "$3" ;;
esac
"""
RCLONE = """#!/usr/bin/env bash
[[ "$1" == copy ]] || exit 0
src="$2"; shift 3
while [[ $# -gt 0 ]]; do
  for f in "$src"/$2; do [[ -e "$f" ]] && cp "$f" "$FAKE_REMOTE/"; done
  shift 2
done
exit 0
"""


@pytest.fixture
def run(tmp_path: Path):
    bin_dir, remote, backups = tmp_path / "bin", tmp_path / "remote", tmp_path / "backups"
    for folder in (bin_dir, remote, tmp_path / "scripts"):
        folder.mkdir()
    for name, body in (("docker", DOCKER), ("rclone", RCLONE)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    script = shutil.copy(SCRIPT, tmp_path / "scripts")  # di luar repo, jadi .env.backup milik server tidak terbaca

    def _run(files: str) -> tuple[int, set[str], set[str]]:
        env = os.environ | {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "BACKUP_DIR": str(backups),
            "RCLONE_REMOTE": "uji:folder",
            "FAKE_FILES": files,
            "FAKE_REMOTE": str(remote),
        }
        result = subprocess.run(["bash", str(script)], env=env, capture_output=True, check=False)  # noqa: S603, S607
        return result.returncode, {p.name for p in backups.iterdir()}, {p.name for p in remote.iterdir()}

    return _run


def test_dump_is_uploaded(run) -> None:
    assert run("/app/storage/backups/daily/whatsapp-1.dump") == (0, {"whatsapp-1.dump"}, {"whatsapp-1.dump"})


def test_files_from_sqlite_image_are_still_uploaded(run) -> None:
    """Setelah 'Kembali ke SQLite', cron masih memakai skrip ini dengan image lama."""
    expected = {"session-1.db.gz", "ai_data-1.db.gz"}
    assert run("/app/storage/backups/daily/session-1.db /app/storage/backups/daily/ai_data-1.db") == (
        0,
        expected,
        expected,
    )


def test_unknown_file_type_fails_instead_of_being_skipped(run) -> None:
    code, _, remote = run("/app/storage/backups/daily/aneh.tar")
    assert code != 0
    assert remote == set()
