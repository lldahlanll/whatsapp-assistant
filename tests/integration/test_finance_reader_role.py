"""Akun finance_reader: data keuangan hanya bisa dibaca; hanya tabel login aplikasi yang bisa ditulis."""

from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.exc import DBAPIError

from tests.pg import reader_url, run_sql, setup_finance_reader

FINANCE_TABLES = ("finance_accounts", "finance_categories", "finance_transactions", "finance_budgets")
LOGIN_TABLES = ("finance_api_devices", "finance_api_sessions", "finance_api_login_state")
SETUP_TABLES = ("finance_api_authenticator", "finance_api_pairings")


async def test_reader_can_only_read_finance_tables(pg_url: str, tmp_path: Path) -> None:
    assert setup_finance_reader(pg_url, tmp_path).returncode == 0
    url = reader_url(pg_url)

    for table in FINANCE_TABLES:
        assert await run_sql(url, f"SELECT count(*) FROM {table}") == 0  # noqa: S608
    everything = await run_sql(
        pg_url, "SELECT string_agg(tablename, ',') FROM pg_tables WHERE schemaname = 'public'"
    )
    others = set(everything.split(",")) - set(FINANCE_TABLES) - set(LOGIN_TABLES) - set(SETUP_TABLES)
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
    expected = (
        [f"{t}:SELECT" for t in FINANCE_TABLES]
        + [f"{t}:{p}" for t in (*LOGIN_TABLES, "finance_api_authenticator") for p in ("INSERT", "SELECT", "UPDATE")]
        + ["finance_api_pairings:SELECT", "finance_api_pairings:UPDATE"]
    )
    assert sorted(granted.split(",")) == sorted(expected)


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


async def test_login_tables_are_writable_only_in_an_explicit_write_transaction(pg_url: str, tmp_path: Path) -> None:
    setup_finance_reader(pg_url, tmp_path)
    url = reader_url(pg_url)
    insert = "INSERT INTO finance_api_login_state (id, failed_attempts) VALUES (1, 0)"
    with pytest.raises(DBAPIError, match="read-only transaction"):
        await run_sql(url, insert)
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        async with conn.transaction():
            await conn.execute("SET TRANSACTION READ WRITE")
            await conn.execute(insert)
            await conn.execute("UPDATE finance_api_login_state SET failed_attempts = 1")
        for sql in ("DELETE FROM finance_api_login_state", "TRUNCATE finance_api_devices"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.execute("SET TRANSACTION READ WRITE")
                    await conn.execute(sql)
    finally:
        await conn.close()


async def test_reader_can_finish_pairing_but_not_create_codes(pg_url: str, tmp_path: Path) -> None:
    setup_finance_reader(pg_url, tmp_path)
    await run_sql(
        pg_url,
        "INSERT INTO finance_api_pairings (id, jid, code_hash, created_at, expires_at) "
        "VALUES ('p1', '628111@s.whatsapp.net', 'h', now(), now())",
    )
    conn = await asyncpg.connect(reader_url(pg_url).replace("+asyncpg", ""))
    try:
        async with conn.transaction():
            await conn.execute("SET TRANSACTION READ WRITE")
            await conn.execute("UPDATE finance_api_pairings SET used_at = now()")
            await conn.execute(
                "INSERT INTO finance_api_authenticator (id, owner_jid, secret, enrolled_at) "
                "VALUES (1, '628111@s.whatsapp.net', 'S', now())"
            )
            await conn.execute("UPDATE finance_api_authenticator SET reset_requested_at = NULL")
        refused = (
            "INSERT INTO finance_api_pairings (id, jid, code_hash, created_at, expires_at) "
            "VALUES ('p2', 'x', 'h', now(), now())",
            "DELETE FROM finance_api_pairings",
            "DELETE FROM finance_api_authenticator",
        )
        for sql in refused:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.execute("SET TRANSACTION READ WRITE")
                    await conn.execute(sql)
    finally:
        await conn.close()
