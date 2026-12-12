# 🚀 Deploy Checklist — WhatsApp Assistant

## 1. Persiapan Sebelum Upload ke Server

- [ ] Pastikan semua file sensitif **TIDAK** ikut ter-upload:
  - `.env` — local dev secrets
  - `.env.docker` — Docker production secrets (**isi manual di server**)
  - `.venv/` — virtual environment (rebuild di Docker)
  - `__pycache__/`, `*.pyc` — Python bytecode

- [ ] File yang **perlu** ada di server:
  ```
  ├── src/
  ├── alembic/
  ├── alembic.ini
  ├── pyproject.toml
  ├── uv.lock
  ├── Dockerfile
  ├── docker-compose.yml
  ├── .dockerignore
  └── .env.example   ← template untuk membuat .env.docker
  ```

---

## 2. Transfer ke Server

### Opsi A — Git (Direkomendasikan)
```bash
# Di local — init dan push ke repo private
git init
git add .
git commit -m "feat: initial production release"
git remote add origin git@github.com:YOUR_ORG/whatsapp-assistant.git
git push -u origin main

# Di server
git clone git@github.com:YOUR_ORG/whatsapp-assistant.git
cd whatsapp-assistant
```

### Opsi B — rsync / SCP
```bash
rsync -avz --exclude='.venv' --exclude='.env' --exclude='.env.docker' \
  --exclude='__pycache__' --exclude='.pytest_cache' --exclude='.ruff_cache' \
  . user@server:/opt/whatsapp-assistant/
```

---

## 3. Setup di Server (Pertama Kali)

```bash
# Masuk ke direktori project
cd /opt/whatsapp-assistant

# Buat file secrets dari template
cp .env.example .env.docker

# Edit .env.docker — isi semua credentials
nano .env.docker
```

**Variabel wajib diisi di `.env.docker`:**
```env
APP_ENV="production"

# API Keys AI
GEMINI_API_KEYS=["YOUR_REAL_KEY"]
GROQ_API_KEYS=["YOUR_REAL_KEY"]
OPENROUTER_API_KEYS=["YOUR_REAL_KEY"]

```

---

## 4. Build & Deploy

```bash
# Build image dan jalankan container
docker-compose up -d --build

# Cek status container
docker-compose ps

# Lihat logs real-time
docker-compose logs -f app
```

---

## 5. Pairing WhatsApp

```bash
# Lihat QR Code untuk scan WhatsApp
docker-compose logs -f app
```

Scan QR Code menggunakan WhatsApp → Perangkat Tertaut → Tambah Perangkat.

---

## 6. Verifikasi

```bash
# Cek API berjalan (jika API_ENABLED=true)
curl http://localhost:8077/health

# Cek bot benar-benar terhubung ke WhatsApp (503 = terputus / menunggu scan QR)
curl http://localhost:8077/health/ready

# Cek container tidak restart-loop; kolom STATUS menampilkan (healthy)/(unhealthy)
docker-compose ps
docker stats whatsapp-platform
```

---

### Log permanen

`docker logs` ikut hilang setiap container dibuat ulang (setiap deploy). Salinan permanen ditulis ke volume
`app_logs` sebagai `logs/app.log` (satu baris JSON per event, dirotasi 10 MB × 10 file, ±110 MB maksimum):

```bash
# 50 baris terakhir
docker exec whatsapp-platform tail -n 50 /app/logs/app.log

# Hanya error, termasuk file lama hasil rotasi
docker exec whatsapp-platform sh -c 'cat /app/logs/app.log* | grep "\"level\": \"error\""'
```

Atur lewat `LOG_FILE_PATH`, `LOG_FILE_MAX_BYTES`, `LOG_FILE_BACKUP_COUNT` di `.env.docker` (kosongkan `LOG_FILE_PATH` untuk mematikan).

---

## 7. Update Berikutnya (tanpa migrasi manual)

Di VPS cukup jalankan:

```bash
./scripts/deploy.sh
```

Skrip ini menjalankan `git pull --ff-only`, menyimpan image lama sebagai `whatsapp-platform:previous`, build ulang, lalu restart container. Migrasi database **tidak perlu dijalankan manual**, karena saat startup app otomatis:

1. Mengecek apakah ada revisi Alembic yang belum diterapkan.
2. Jika ada, membuat backup SQLite di `storage/backups/` (5 terbaru disimpan). Jika backup gagal, migrasi dibatalkan.
3. Menjalankan `alembic upgrade head`. Jika migrasi gagal, app berhenti dan tidak jalan dengan skema setengah jadi.

Skrip menunggu log `Alembic migrations completed`; jika gagal, 50 baris log terakhir ditampilkan.

### Rollback

```bash
./scripts/deploy.sh --rollback
```

Jika migrasi sudah mengubah skema dan versi lama tidak cocok, restore backup:

```bash
docker compose stop app
docker compose run --rm --no-deps --entrypoint sh app -c 'ls -lt /app/storage/backups/'
docker compose run --rm --no-deps --entrypoint sh app -c 'cp /app/storage/backups/<file-backup>.db /app/storage/session.db'
./scripts/deploy.sh --rollback
```

> **Setelah restore**, hapus file pendamping WAL agar tidak tertimpa data lama:
> `rm -f /app/storage/session.db-wal /app/storage/session.db-shm` (DB utama memakai mode WAL).

#### Snapshot otomatis sebelum reset data finance

Sebelum `reset` data finance dijalankan, aplikasi membuat snapshot di `storage/backups/snapshots/`
(`session-pre-reset-<waktu>.db`, 10 terbaru disimpan). Jika snapshot gagal, reset dibatalkan.
Untuk memulihkan, hentikan app lalu salin snapshot ke `storage/session.db` (dan hapus file `-wal`/`-shm`).

> **Catatan WAL:** saat menyalin DB secara manual saat app berjalan, salin juga `session.db-wal`,
> atau gunakan perintah backup SQLite (`sqlite3 session.db ".backup out.db"`).

#### Pengecekan konsistensi data finance

Skrip baca-saja untuk memeriksa saldo vs transaksi, saldo minus, referensi yatim, serta kategori/idempotency_key ganda:

```bash
docker compose run --rm --no-deps --entrypoint python app scripts/reconcile_finance.py /app/storage/session.db
```

Exit code 0 = bersih, 1 = ada temuan. Jalankan sebelum dan sesudah deploy yang menyentuh skema finance.
(Pastikan folder `scripts/` ikut di image, atau jalankan dari host terhadap salinan DB.)

### Backup harian ke luar server

Backup saat migrasi dan snapshot sebelum reset tersimpan di volume yang sama dengan database, jadi
ikut hilang jika VPS rusak. `scripts/backup_offsite.sh` membuat backup harian `session.db` (finance,
chat) dan `ai_data.db` (memori AI), memeriksa integritasnya, mengompresnya ke `~/nara-backups/`,
lalu meng-upload-nya lewat [rclone](https://rclone.org) ke Google Drive, S3, atau penyimpanan lain.
File sesi login WhatsApp (`storage/sessions/`) sengaja tidak ikut: isinya kredensial, dan jika
hilang cukup scan QR ulang.

**1. Siapkan rclone (sekali).** Backup berisi data keuangan dan seluruh chat, jadi bungkus remote-nya
dengan `crypt` agar file di cloud terenkripsi:

```bash
sudo apt install rclone
rclone config   # buat remote "gdrive" (Google Drive), lalu remote "gdrive-crypt" tipe crypt → gdrive:nara-backups
```

Simpan password crypt di password manager. Tanpa password itu backup tidak bisa dibuka.

**2. Konfigurasi** di `.env.backup` (root repo, sudah di-`.gitignore`):

```bash
RCLONE_REMOTE=gdrive-crypt:
REMOTE_KEEP_DAYS=365   # 0 = tidak pernah dihapus dari remote
HOST_KEEP_DAYS=30
```

**3. Coba manual, lalu jadwalkan** (`crontab -e`, jam 02:00 setiap hari):

```bash
./scripts/backup_offsite.sh
```

```
0 2 * * * /home/<user>/whatsapp-assistant/scripts/backup_offsite.sh >> /home/<user>/nara-backups/backup.log 2>&1
```

Cek sesekali `tail ~/nara-backups/backup.log`. Baris `GAGAL` berarti backup hari itu tidak terjadi.

**Restore** (ganti nama file sesuai backup yang dipilih):

```bash
rclone copy gdrive-crypt:session-20261211T020000Z.db.gz .   # atau ambil dari ~/nara-backups/
gunzip session-20261211T020000Z.db.gz && chmod 644 session-20261211T020000Z.db
docker compose stop app
docker compose run --rm --no-deps -v "$PWD":/restore:ro --entrypoint sh app -c \
  'cp /restore/session-20261211T020000Z.db /app/storage/session.db && rm -f /app/storage/session.db-wal /app/storage/session.db-shm'
docker compose start app
```

Untuk `ai_data.db` caranya sama, dengan nama file `ai_data-*.db`. Lakukan restore percobaan sekali setelah setup, agar yakin backup benar-benar bisa dipakai.

### Aturan saat development (di local)

Setiap kali mengubah model di `infrastructure/database/models.py`, buat file migrasi lalu commit bersama perubahan model:

```bash
uv run alembic revision --autogenerate -m "deskripsi_perubahan"
```

Test `tests/integration/test_migrations.py` akan **gagal** jika model berubah tanpa migrasi, atau jika migrasi tidak bisa upgrade/downgrade. Jalankan `uv run pytest` sebelum push.

Agar update aman tanpa downtime saat rollback, usahakan migrasi bersifat *additive* (tambah kolom nullable/tabel baru). Hapus atau ubah nama kolom dilakukan bertahap di rilis terpisah.

---

## ⚠️ Keamanan — Wajib Diperhatikan

> **JANGAN PERNAH** commit file `.env` atau `.env.docker` ke Git.  
> Keduanya sudah masuk `.gitignore`.

- Gunakan password yang kuat untuk API Keys
- Set `API_KEY` di `.env.docker`; tanpa itu endpoint `/api/v1/*` ditolak (503)
- Port API di-publish hanya ke `127.0.0.1` secara default. Untuk akses dari luar set `API_BIND=0.0.0.0` di `.env` compose, dan taruh di belakang reverse proxy TLS (HTTP polos mengirim API key tanpa enkripsi)
- Pertimbangkan firewall untuk membatasi akses port `8077` hanya dari IP tertentu
- Rotate API keys secara berkala
