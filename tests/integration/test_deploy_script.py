"""scripts/deploy.sh --rollback: API keuangan ikut diperbarui, tetapi tidak boleh menggagalkan bot."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "deploy.sh"

DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$DOCKER_CALLS"
[[ "$*" == *finance-api* ]] && exit "$FINANCE_EXIT"
exit 0
"""


@pytest.fixture
def rollback(tmp_path: Path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "bin").mkdir()
    script = shutil.copy(SCRIPT, tmp_path / "scripts")
    (tmp_path / "bin" / "docker").write_text(DOCKER)
    (tmp_path / "bin" / "docker").chmod(0o755)
    calls = tmp_path / "calls"

    def _run(has_api: bool, finance_exit: int = 0) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        if has_api:
            (tmp_path / ".env.finance-api").touch()
        env = os.environ | {
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "DOCKER_CALLS": str(calls),
            "FINANCE_EXIT": str(finance_exit),
        }
        result = subprocess.run(  # noqa: S603
            ["bash", str(script), "--rollback"], env=env, capture_output=True, text=True, check=False  # noqa: S607
        )
        return result, calls.read_text().splitlines()

    return _run


def test_without_finance_api_nothing_changes(rollback) -> None:
    result, calls = rollback(has_api=False)
    assert result.returncode == 0
    assert calls[-1] == "compose up -d --no-build app"
    assert not any("finance-api" in call for call in calls)


def test_finance_api_is_updated_after_the_bot(rollback) -> None:
    result, calls = rollback(has_api=True)
    assert result.returncode == 0
    assert calls[-2] == "compose up -d --no-build app"
    assert calls[-1].startswith("compose --profile finance-api up -d --no-deps --no-build")
    assert calls[-1].endswith(" finance-api")


def test_finance_api_failure_is_only_a_warning(rollback) -> None:
    result, _ = rollback(has_api=True, finance_exit=1)
    assert result.returncode == 0
    assert "Rollback selesai" in result.stdout
    assert "docker logs whatsapp-finance-api" in result.stderr
