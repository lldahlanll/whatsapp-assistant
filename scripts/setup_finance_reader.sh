#!/usr/bin/env bash
# =============================================================================
# setup_finance_reader.sh — Siapkan akun PostgreSQL untuk API keuangan.
#
# Akun `finance_reader` hanya bisa membaca empat tabel finance, dan hanya bisa menulis ke tabel
# login aplikasi (finance_api_*). Transaksinya hanya-baca kecuali kode login membukanya. Password diambil dari
# FINANCE_API_DATABASE_URL di .env.finance-api. Aman dijalankan berulang, dan WAJIB diulang setelah
# mengganti password atau memulihkan backup (hak akses tidak ikut tersimpan di backup).
#
# Usage: ./scripts/setup_finance_reader.sh
# =============================================================================
set -euo pipefail

cd "$(dirname "$0")/.."

fail() { printf '[finance-reader] GAGAL: %s\n' "$*" >&2; exit 1; }

[[ -f .env.finance-api ]] || fail ".env.finance-api belum ada. Salin dari .env.finance-api.example lalu isi."

line="$(grep -E '^FINANCE_API_DATABASE_URL=' .env.finance-api | tail -n 1 || true)"
[[ "$line" =~ ://finance_reader:([A-Za-z0-9]{24,})@ ]] \
    || fail "FINANCE_API_DATABASE_URL harus memakai akun finance_reader dengan password dari 'openssl rand -hex 24'."
password="${BASH_REMATCH[1]}"

# Password hanya lewat stdin, jadi tidak muncul di daftar proses.
{
    printf "\\set password '%s'\n" "$password"
    cat <<'SQL'
BEGIN;
SELECT 'CREATE ROLE finance_reader' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'finance_reader') \gexec
ALTER ROLE finance_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    CONNECTION LIMIT 20 PASSWORD :'password';
ALTER ROLE finance_reader SET default_transaction_read_only = on;
ALTER ROLE finance_reader SET statement_timeout = '10s';

-- Database hasil pemulihan backup kembali terbuka untuk semua akun; tutup lagi.
REVOKE ALL ON DATABASE :"DBNAME" FROM PUBLIC;
REVOKE ALL ON DATABASE :"DBNAME" FROM finance_reader;
GRANT CONNECT ON DATABASE :"DBNAME" TO finance_reader;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM finance_reader;
REVOKE ALL ON SCHEMA public FROM finance_reader;
GRANT USAGE ON SCHEMA public TO finance_reader;
GRANT SELECT ON finance_accounts, finance_categories, finance_transactions, finance_budgets TO finance_reader;
GRANT SELECT, INSERT, UPDATE ON finance_api_devices, finance_api_sessions, finance_api_login_state TO finance_reader;
GRANT SELECT, INSERT, UPDATE ON finance_api_authenticator TO finance_reader;
-- Kode pemasangan dibuat bot; finance-api hanya memakainya.
GRANT SELECT, UPDATE ON finance_api_pairings TO finance_reader;
COMMIT;
SQL
} | docker exec -i whatsapp-postgres psql -X -q -v ON_ERROR_STOP=1 -U postgres -d whatsapp >/dev/null \
    || fail "PostgreSQL menolak perubahan. Pastikan whatsapp-postgres berjalan dan bot sudah pernah dinyalakan."

echo "[finance-reader] Akun finance_reader siap."
