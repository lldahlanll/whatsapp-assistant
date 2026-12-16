"""Akun finance_reader dan skrip token: API hanya bisa membaca empat tabel finance."""

import hashlib
import os
import re
import subprocess
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.exc import DBAPIError

from tests.pg import reader_url, run_sql, setup_finance_reader

SCRIPTS = Path(__file__).parents[2] / "scripts"
FINANCE_TABLES = ("finance_accounts", "finance_categories", "finance_transactions", "finance_budgets")


async def test_reader_can_only_read_finance_tables(pg_url: str, tmp_path: Path) -> None:
    assert setup_finance_reader(pg_url, tmp_path).returncode == 0
    url = reader_url(pg_url)

    for table in FINANCE_TABLES:
        assert await run_sql(url, f"SELECT count(*) FROM {table}") == 0  # noqa: S608
    everything = await run_sql(
        pg_url, "SELECT string_agg(tablename, ',') FROM pg_tables WHERE schemaname = 'public'"
    )
    others = set(everything.split(",")) - set(FINANCE_TABLES)
    assert {"whatsapp_messages", "ai_user_memory", "finance_audit_log"} <= others
    for table in others:
        with pytest.raises(DBAPIError, match="permission denied"):
            await run_sql(url, f"SELECT 1 FROM {table}")  # noqa: S608


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO finance_categories SELECT * FROM finance_categories",
        "UPDATE finance_accounts SET balance = 0",
        "DELETE FROM finance_transactions",
        "TRUNCATE finance_budgets",
        "CREATE TABLE baru (id int)",
    ],
)
async def test_writes_are_refused_even_without_read_only_mode(pg_url: str, tmp_path: Path, sql: str) -> None:
    setup_finance_reader(pg_url, tmp_path)
    url = reader_url(pg_url)

    with pytest.raises(DBAPIError, match=r"read-only transaction|permission denied"):
        await run_sql(url, sql)
    # Mode hanya-baca bisa dimatikan oleh pemakai akun, jadi hak aksesnya sendiri harus menolak.
    conn = await asyncpg.connect(
        url.replace("+asyncpg", ""), server_settings={"default_transaction_read_only": "off"}
    )
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute(sql)
    finally:
        await conn.close()


async def test_reader_settings(pg_url: str, tmp_path: Path) -> None:
    setup_finance_reader(pg_url, tmp_path)
    url = reader_url(pg_url)
    assert await run_sql(url, "SHOW statement_timeout") == "10s"
    assert await run_sql(url, "SHOW default_transaction_read_only") == "on"
    admin = "SELECT rolsuper OR rolcreatedb OR rolcreaterole FROM pg_roles WHERE rolname = current_user"
    assert await run_sql(url, admin) is False


async def test_rerun_removes_extra_privileges(pg_url: str, tmp_path: Path) -> None:
    setup_finance_reader(pg_url, tmp_path)
    await run_sql(pg_url, "GRANT ALL ON whatsapp_messages, finance_accounts TO finance_reader")

    assert setup_finance_reader(pg_url, tmp_path).returncode == 0

    granted = await run_sql(
        pg_url,
        "SELECT string_agg(table_name || ':' || privilege_type, ',' ORDER BY table_name) "
        "FROM information_schema.role_table_grants WHERE grantee = 'finance_reader'",
    )
    assert granted == ",".join(f"{t}:SELECT" for t in sorted(FINANCE_TABLES))


@pytest.mark.parametrize("password", ["", "ISI_PASSWORD", "pendek", "ada'kutip" + "a" * 40])
def test_bad_password_is_refused_without_being_printed(pg_url: str, tmp_path: Path, password: str) -> None:
    result = setup_finance_reader(pg_url, tmp_path, password=password)
    assert result.returncode != 0
    assert "openssl rand -hex 24" in result.stderr
    if password not in ("", "ISI_PASSWORD"):
        assert password not in result.stdout + result.stderr


def test_missing_env_file_is_explained(pg_url: str, tmp_path: Path) -> None:
    result = setup_finance_reader(pg_url, tmp_path, password=None)
    assert result.returncode != 0
    assert ".env.finance-api" in result.stderr


def test_token_script_prints_matching_hash() -> None:
    def run() -> tuple[str, str]:
        out = subprocess.run(  # noqa: S603
            ["bash", str(SCRIPTS / "finance_api_token.sh")],  # noqa: S607
            env=os.environ, capture_output=True, text=True, check=True,
        ).stdout
        [digest] = re.findall(r"^FINANCE_API_TOKEN_SHA256=([0-9a-f]{64})$", out, re.M)
        [token] = re.findall(r"^([0-9a-f]{64})$", out, re.M)
        return token, digest

    token, digest = run()
    assert digest == hashlib.sha256(token.encode()).hexdigest()
    assert run()[0] != token
