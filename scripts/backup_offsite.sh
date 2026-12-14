#!/usr/bin/env bash
# =============================================================================
# backup_offsite.sh — Backup harian database (finance, chat, memori AI) ke luar container,
# lalu (opsional tapi disarankan) ke luar server lewat rclone.
#
# Alur:
#   1. Di dalam container: pg_dump (format custom, sudah terkompresi) + pemeriksaan arsip,
#      disimpan di storage/backups/daily/ (rotasi KEEP_IN_CONTAINER).
#   2. Salin hasilnya ke BACKUP_DIR di host, hapus yang lebih tua dari HOST_KEEP_DAYS.
#   3. Jika RCLONE_REMOTE diisi: upload ke remote (Google Drive, S3, dll).
#
# Usage:
#   ./scripts/backup_offsite.sh
#
# Konfigurasi (env, atau file .env.backup di root repo):
#   BACKUP_DIR         Folder di host           (default: $HOME/nara-backups)
#   KEEP_IN_CONTAINER  Jumlah backup di volume  (default: 7)
#   HOST_KEEP_DAYS     Umur maks file di host   (default: 30)
#   RCLONE_REMOTE      Tujuan rclone, mis. gdrive-crypt:nara-backups (kosong = tidak upload)
#   REMOTE_KEEP_DAYS   Umur maks file di remote (default: 0 = tidak pernah dihapus)
#   CONTAINER_NAME     Nama container           (default: whatsapp-platform)
#
# Cron harian jam 02:00 (lihat DEPLOY.md):
#   0 2 * * * /path/ke/repo/scripts/backup_offsite.sh >> $HOME/nara-backups/backup.log 2>&1
# =============================================================================

set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env.backup ]]; then
    set -a
    # shellcheck disable=SC1091
    source .env.backup
    set +a
fi

CONTAINER="${CONTAINER_NAME:-whatsapp-platform}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/nara-backups}"
KEEP_IN_CONTAINER="${KEEP_IN_CONTAINER:-7}"
HOST_KEEP_DAYS="${HOST_KEEP_DAYS:-30}"
RCLONE_REMOTE="${RCLONE_REMOTE:-}"
REMOTE_KEEP_DAYS="${REMOTE_KEEP_DAYS:-0}"

log() { printf '[backup %s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
fail() { log "GAGAL: $*" >&2; exit 1; }

[[ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null)" == "true" ]] \
    || fail "Container $CONTAINER tidak berjalan."

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"  # berisi data keuangan & chat: hanya pemilik yang boleh baca

log "Membuat backup di dalam container..."
output="$(docker exec "$CONTAINER" python -m whatsapp_platform.infrastructure.database.daily_backup \
    --keep "$KEEP_IN_CONTAINER")" || fail "Backup di dalam container gagal (lihat pesan di atas)."

count=0
while IFS= read -r path; do
    [[ -n "$path" ]] || continue
    name="$(basename "$path")"
    # Hanya dua jenis ini yang ikut upload dan rotasi di bawah; jenis lain jangan sampai terlewat diam-diam.
    [[ "$name" == *.dump || "$name" == *.db ]] || fail "Jenis file backup tidak dikenal: $name"
    docker cp "$CONTAINER:$path" "$BACKUP_DIR/$name" >/dev/null || fail "Gagal menyalin $path dari container."
    if [[ "$name" == *.db ]]; then  # image versi SQLite (lihat 'Kembali ke SQLite' di DEPLOY.md)
        gzip -f "$BACKUP_DIR/$name"
        name="$name.gz"
    fi
    chmod 600 "$BACKUP_DIR/$name"
    log "Tersimpan: $BACKUP_DIR/$name"
    count=$((count + 1))
done <<< "$output"
[[ $count -gt 0 ]] || fail "Container tidak melaporkan file backup apa pun."

# *.db.gz = backup dari masa SQLite; ikut aturan umur yang sama.
find "$BACKUP_DIR" -maxdepth 1 \( -name '*.dump' -o -name '*.db.gz' \) -mtime +"$HOST_KEEP_DAYS" -print -delete \
    | sed 's/^/[backup] Dihapus (lebih dari '"$HOST_KEEP_DAYS"' hari): /'

if [[ -z "$RCLONE_REMOTE" ]]; then
    log "PERINGATAN: RCLONE_REMOTE kosong. Backup hanya ada di server ini dan ikut hilang jika server rusak."
    exit 0
fi

# Tanpa "remote:" rclone menganggapnya folder lokal, jadi backup diam-diam tidak keluar server.
[[ "$RCLONE_REMOTE" == *:* ]] || fail "RCLONE_REMOTE harus berformat <remote>:<folder>, mis. gdrive-crypt:nara-backups."
command -v rclone >/dev/null || fail "rclone belum terpasang, tetapi RCLONE_REMOTE diisi."
log "Upload ke $RCLONE_REMOTE ..."
rclone copy "$BACKUP_DIR" "$RCLONE_REMOTE" --include '*.dump' --include '*.db.gz' || fail "Upload rclone gagal."
if [[ "$REMOTE_KEEP_DAYS" -gt 0 ]]; then
    rclone delete "$RCLONE_REMOTE" --include '*.dump' --include '*.db.gz' --min-age "${REMOTE_KEEP_DAYS}d" \
        || fail "Gagal menghapus backup lama di remote."
fi
log "Selesai: $count file di-backup dan di-upload."
