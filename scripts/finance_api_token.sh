#!/usr/bin/env bash
# Buat token baru untuk aplikasi Flutter. Server hanya menyimpan hash-nya, jadi token ini tidak bisa
# ditampilkan lagi. Skrip ini tidak mengubah file apa pun.
set -euo pipefail

token="$(openssl rand -hex 32)"
hash="$(printf '%s' "$token" | sha256sum | cut -d ' ' -f 1)"

cat <<TEXT
Token untuk aplikasi (hanya ditampilkan sekali, simpan di password manager):

$token

Ganti baris ini di .env.finance-api, lalu jalankan:
docker compose --profile finance-api up -d --no-deps --no-build --force-recreate finance-api

FINANCE_API_TOKEN_SHA256=$hash
TEXT
