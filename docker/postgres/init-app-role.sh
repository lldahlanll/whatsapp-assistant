#!/usr/bin/env bash
# Dijalankan image postgres satu kali, saat volume datanya masih kosong.
# Bot memakai akun biasa tanpa hak admin; akun `postgres` hanya untuk perawatan dari dalam container.
set -euo pipefail

: "${APP_DB_PASSWORD:?APP_DB_PASSWORD belum diisi di .env.postgres}"

# \getenv: password dibaca psql dari environment, jadi tidak muncul di daftar proses.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv app_password APP_DB_PASSWORD
CREATE ROLE whatsapp_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
CREATE DATABASE whatsapp OWNER whatsapp_app;
REVOKE ALL ON DATABASE whatsapp FROM PUBLIC;
SQL
