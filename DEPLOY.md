# 🚀 Deploy Checklist — WhatsApp Assistant

## 1. Persiapan Sebelum Upload ke Server

- [ ] Pastikan semua file sensitif **TIDAK** ikut ter-upload:
  - `.env` — local dev secrets
  - `.env.docker` — Docker production secrets (**isi manual di server**)
  - `.env.postgres` — password database (**isi manual di server**)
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
  ├── docker/postgres/
  ├── .dockerignore
  ├── .env.example            ← template untuk membuat .env.docker
  └── .env.postgres.example   ← template untuk membuat .env.postgres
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
rsync -avz --exclude='.venv' --exclude='.env' --exclude='.env.docker*' --exclude='.env.postgres' \
  --exclude='.env.finance-api' \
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
cp .env.postgres.example .env.postgres
chmod 600 .env.docker .env.postgres

# Isi dua password database, masing-masing dari `openssl rand -hex 24`
nano .env.postgres

# Isi semua credentials, termasuk DATABASE_URL
nano .env.docker
```

> Sudah punya data dari versi SQLite? Jangan nyalakan bot dulu. Ikuti [Pindah dari SQLite](#8-pindah-dari-sqlite).

**Variabel wajib diisi di `.env.docker`:**
```env
APP_ENV="production"

# Password sama dengan APP_DB_PASSWORD di .env.postgres
DATABASE_URL="postgresql+asyncpg://whatsapp_app:APP_DB_PASSWORD@postgres:5432/whatsapp"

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

Container `whatsapp-postgres` menyala lebih dulu, dan bot menunggu sampai database siap. Akun `whatsapp_app` dan
database `whatsapp` dibuat otomatis **hanya saat volume `postgres_data` masih kosong**. Mengubah `.env.postgres`
setelah itu tidak mengubah password di database; pakai `ALTER ROLE` lewat `docker exec -it whatsapp-postgres psql -U postgres`.

Jika `whatsapp-postgres` tidak pernah `healthy` pada pemasangan **pertama**, biasanya password di `.env.postgres` masih
kosong (cek `docker logs whatsapp-postgres`). Isi password, lalu buat ulang volumenya. Perintah ini **menghapus isi
database**, jadi hanya untuk pemasangan yang belum pernah berhasil:

```bash
docker compose rm -sf postgres
docker volume rm whatsapp-assistant_postgres_data   # nama lengkapnya: docker volume ls | grep postgres_data
docker compose up -d --wait postgres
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
2. Jika ada, membuat backup `pg_dump` di `storage/backups/` (5 terbaru disimpan). Jika backup gagal, migrasi dibatalkan.
3. Menjalankan `alembic upgrade head`. Jika migrasi gagal, app berhenti dan tidak jalan dengan skema setengah jadi.

Skrip menunggu log `Alembic migrations completed`; jika gagal, 50 baris log terakhir ditampilkan.

Jika `.env.finance-api` ada, [API keuangan](#9-api-keuangan-untuk-aplikasi) ikut diperbarui. Kegagalannya hanya menjadi
peringatan.

### Rollback

```bash
./scripts/deploy.sh --rollback
```

Jika migrasi sudah mengubah skema dan versi lama tidak cocok, [pulihkan backup](#memulihkan-backup) sebelum migrasi
itu lebih dulu. File backup di volume bot bisa disalin ke host:

```bash
docker exec whatsapp-platform ls -lt storage/backups/
docker cp whatsapp-platform:/app/storage/backups/<nama-file>.dump .
```

#### Snapshot otomatis sebelum reset data finance

Sebelum `reset` data finance dijalankan, aplikasi membuat snapshot di `storage/backups/snapshots/`
(`whatsapp-pre-reset-<waktu>.dump`, 10 terbaru disimpan). Jika snapshot gagal, reset dibatalkan.

#### Pengecekan konsistensi data finance

Skrip baca-saja untuk memeriksa saldo vs transaksi, saldo minus, referensi yatim, serta kategori/idempotency_key ganda:

```bash
docker exec whatsapp-platform python scripts/reconcile_finance.py
```

Exit code 0 = bersih, 1 = ada temuan. Jalankan sebelum dan sesudah deploy yang menyentuh skema finance.

### Memulihkan backup

Database lama hanya diganti namanya, jadi masih bisa dikembalikan jika pemulihan gagal. Perintahnya disambung dengan
`&&` supaya berhenti di langkah yang gagal dan bot tidak menyala dengan database kosong:

```bash
BACKUP=~/nara-backups/whatsapp-20261215T190000Z.dump   # ganti dengan backup yang dipilih

test -s "$BACKUP" \
  && docker compose stop app \
  && { docker ps -q --filter name=^whatsapp-finance-api$ | xargs -r docker stop; } \
  && docker exec whatsapp-postgres psql -U postgres -c 'ALTER DATABASE whatsapp RENAME TO whatsapp_lama' \
  && docker exec whatsapp-postgres createdb -U postgres -O whatsapp_app whatsapp \
  && docker exec -i whatsapp-postgres pg_restore -U whatsapp_app -d whatsapp --no-owner --single-transaction < "$BACKUP" \
  && docker compose start app \
  && echo "PEMULIHAN BERHASIL"
```

Jika memakai [API keuangan](#9-api-keuangan-untuk-aplikasi), hak aksesnya tidak ikut di backup. Pasang lagi lalu nyalakan
(API baru menjawab setelah belasan detik):

```bash
./scripts/setup_finance_reader.sh && docker start whatsapp-finance-api
```

Setelah memeriksa isinya benar: `docker exec whatsapp-postgres dropdb -U postgres whatsapp_lama`.

**Jika tulisan `PEMULIHAN BERHASIL` tidak muncul**, jangan hapus `whatsapp_lama`, karena itu data aslinya. Lihat dulu
database apa saja yang ada dengan `docker exec whatsapp-postgres psql -U postgres -l`:

- `whatsapp_lama` **tidak ada**: data belum tersentuh. Perbaiki penyebabnya, lalu `docker compose start app`.
- `whatsapp_lama` **ada**: kembalikan dengan perintah ini, lalu ulangi pemulihan jika perlu. API keuangan bisa langsung
  dinyalakan lagi dengan `docker start whatsapp-finance-api`.

```bash
docker exec whatsapp-postgres dropdb -U postgres --if-exists whatsapp \
  && docker exec whatsapp-postgres psql -U postgres -c 'ALTER DATABASE whatsapp_lama RENAME TO whatsapp' \
  && docker compose start app
```

### Backup harian ke luar server

Backup saat migrasi dan snapshot sebelum reset tersimpan di volume yang sama dengan database, jadi
ikut hilang jika VPS rusak. `scripts/backup_offsite.sh` membuat backup harian seluruh database (finance,
chat, memori AI) dengan `pg_dump`, memeriksa arsipnya, menyalinnya ke `~/nara-backups/`, lalu meng-upload-nya lewat [rclone](https://rclone.org) ke Google Drive, S3, atau penyimpanan lain.
File sesi login WhatsApp (`storage/<SESSION_NAME>.db`) sengaja tidak ikut: isinya kredensial, dan jika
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

> Jika cron memakai **salinan** skrip di luar repo (mis. `~/nara-backups/scripts/backup_offsite.sh`), `git pull` tidak
> memperbaruinya. Salin ulang setiap kali skrip di repo berubah.

Cek sesekali `tail ~/nara-backups/backup.log`. Baris `GAGAL` berarti backup hari itu tidak terjadi.

**Restore:** ambil file dari `~/nara-backups/` atau `rclone copy gdrive-crypt:<nama-file>.dump .`, lalu ikuti
[Memulihkan backup](#memulihkan-backup). Lakukan restore percobaan sekali setelah setup, agar yakin backup
benar-benar bisa dipakai.

### Aturan saat development (di local)

Setiap kali mengubah model di `infrastructure/database/models.py`, buat file migrasi lalu commit bersama perubahan model:

```bash
uv run alembic revision --autogenerate -m "deskripsi_perubahan"
```

Test `tests/integration/test_migrations.py` akan **gagal** jika model berubah tanpa migrasi, atau jika migrasi tidak bisa upgrade/downgrade. Jalankan `uv run pytest` sebelum push.

Agar update aman tanpa downtime saat rollback, usahakan migrasi bersifat *additive* (tambah kolom nullable/tabel baru). Hapus atau ubah nama kolom dilakukan bertahap di rilis terpisah.

---

## 8. Pindah dari SQLite

Hanya untuk server yang sebelumnya memakai `session.db` dan `ai_data.db`. Bot mati beberapa menit, dan **pesan yang
masuk selama itu tidak diproses**. Sesi login WhatsApp tidak berubah, jadi tidak perlu scan QR ulang.

**1. Siapkan selagi bot lama masih berjalan**

```bash
git pull --ff-only
docker tag whatsapp-platform:latest whatsapp-platform:sqlite   # :previous akan tertimpa deploy berikutnya

cp .env.postgres.example .env.postgres && chmod 600 .env.postgres
nano .env.postgres                                             # dua password dari `openssl rand -hex 24`

docker compose build app
docker compose up -d --wait postgres    # harus `Healthy` sebelum lanjut
```

**2. Backup terakhir dengan versi SQLite, lalu hentikan bot**

```bash
~/nara-backups/scripts/backup_offsite.sh    # salinan lama; versi di repo sudah khusus PostgreSQL
docker compose stop app
```

**3. Arahkan bot ke PostgreSQL**

```bash
cp -p .env.docker .env.docker.sqlite && chmod 600 .env.docker.sqlite
nano .env.docker    # ganti DATABASE_URL (lihat .env.postgres.example), hapus AI_DATABASE_PATH
```

**4. Pindahkan data**

```bash
IMPORT="docker compose run --rm --entrypoint python app -m whatsapp_platform.infrastructure.database.import_sqlite \
  --session-db storage/session.db --ai-db storage/ai_data.db"

docker compose run --rm --entrypoint alembic app upgrade head \
  && $IMPORT --dry-run \
  && $IMPORT \
  && docker compose run --rm --entrypoint python app scripts/reconcile_finance.py
```

Lanjut ke langkah 5 **hanya** jika muncul `Selesai, semua baris cocok.` dan `HASIL: OK`. Jika tidak, bot lama bisa
langsung dinyalakan lagi lewat [Kembali ke SQLite](#kembali-ke-sqlite).

Pemindah data membandingkan setiap nilai setelah menulis. Jika ada satu saja yang berbeda, tidak ada yang tersimpan.
File SQLite hanya dibaca.

**5. Nyalakan dan periksa**

```bash
docker compose up -d app
curl http://localhost:8077/health/ready
```

Kirim `!ping`, `!finance saldo`, `!pengingat`, dan `!ai status`. Setelah itu perbarui salinan skrip backup yang dipakai
cron dan jalankan sekali:

```bash
cp scripts/backup_offsite.sh ~/nara-backups/scripts/ && ~/nara-backups/scripts/backup_offsite.sh
```

### Kembali ke SQLite

Data yang masuk setelah pindah **tidak** ikut kembali, jadi lakukan hanya jika pemindahan bermasalah:

```bash
docker compose stop app
cp -p .env.docker.sqlite .env.docker
docker tag whatsapp-platform:sqlite whatsapp-platform:latest
docker compose up -d --no-build app
```

Simpan `storage/session.db`, `storage/ai_data.db`, dan image `:sqlite` sampai yakin semuanya berjalan baik.

---

## 9. API Keuangan untuk Aplikasi

Opsional. Container `whatsapp-finance-api` menyajikan data keuangan untuk aplikasi HP: data keuangan hanya bisa dibaca,
dan tetap jalan saat bot mati. Aplikasi masuk dengan nomor WhatsApp dan kode dari aplikasi authenticator, lalu dengan
sidik jari atau Face ID. Bot harus sudah pernah dinyalakan supaya tabelnya ada. Langkah ini butuh subdomain yang sampai ke
server (lewat DNS biasa atau Cloudflare Tunnel, lihat langkah 3), dan Nginx Proxy Manager di jaringan Docker `shared_network`.

**1. Siapkan pengaturan**

```bash
cp .env.finance-api.example .env.finance-api && chmod 600 .env.finance-api
openssl rand -hex 24             # password database, pengganti ISI_PASSWORD
nano .env.finance-api            # isi password, FINANCE_API_OWNER_JID, dan FINANCE_API_OWNER_PHONE
```

`FINANCE_API_OWNER_PHONE` adalah nomor yang diketik di aplikasi, ditulis dengan kode negara tanpa `+` atau `0`
(misalnya `6281234567890`). `FINANCE_API_OWNER_JID` harus sama persis dengan yang tersimpan di database:

```bash
docker exec whatsapp-postgres psql -U postgres -d whatsapp -Atc 'SELECT DISTINCT owner_jid FROM finance_categories'
```

**2. Buat akun database dan nyalakan**

```bash
./scripts/setup_finance_reader.sh \
  && docker compose --profile finance-api up -d --no-deps --no-build --wait finance-api
```

Jika gagal, `docker logs whatsapp-finance-api` menyebut pengaturan mana yang salah.

**3. Sambungkan domain.** Caranya tergantung bagaimana subdomain sampai ke server.

*a. Server di belakang Cloudflare Tunnel* (IP server lokal, `cloudflared` berjalan di host). Ini cara yang dipakai server
produksi saat ini.

1. Cloudflare → *Zero Trust* → *Networks* → *Tunnels* → tunnel server ini → *Configure* → tab *Public Hostname* → *Add a
   public hostname*: isi subdomain dan domain, *Type* `HTTP`, *URL* `localhost:80` (Nginx Proxy Manager). Record DNS
   dibuat otomatis. Pakai subdomain satu tingkat (`x.domain`), karena sertifikat gratis Cloudflare tidak mencakup
   `a.b.domain`.
2. Nginx Proxy Manager → *Proxy Hosts* → *Add Proxy Host*:

| Tab | Isian |
|---|---|
| Details | *Domain Names*: subdomain Anda. *Scheme*: `http`. *Forward Hostname*: `whatsapp-finance-api`. *Port*: `8079`. Aktifkan *Block Common Exploits*, dan **jangan** aktifkan *Cache Assets* |
| SSL | **Biarkan kosong.** HTTPS ditangani Cloudflare, dan tunnel mengirim HTTP biasa ke NPM, jadi *Force SSL* di sini membuat redirect berulang |

Pastikan *SSL/TLS* → *Edge Certificates* → *Always Use HTTPS* aktif di Cloudflare, supaya kode dan token tidak pernah
terkirim lewat HTTP polos. Periksa: `curl -sI http://SUBDOMAIN_ANDA/health` harus menjawab `301` ke `https://`.

*b. DNS mengarah langsung ke IP publik server* (port 80 dan 443 terbuka ke NPM): buat record `A` subdomain ke IP server,
lalu buat Proxy Host dengan tab *Details* yang sama seperti di atas, dan di tab *SSL* pilih *Request a new SSL
Certificate* serta aktifkan *Force SSL* dan *HTTP/2 Support*.

**4. Periksa** dari komputer lain. Yang pertama harus `{"status":"ok"}`, yang kedua harus ditolak dengan `unauthorized`:

```bash
curl https://SUBDOMAIN_ANDA/health
curl https://SUBDOMAIN_ANDA/v1/summary
```

**5. Pasang authenticator dari aplikasi.** Tidak ada langkah terminal. Di aplikasi Cashflow ketuk *Pasang lewat
WhatsApp*, kirim `!cashflow` ke bot dari nomor `FINANCE_API_OWNER_JID` (chat pribadi), lalu ketik kode balasannya.
Aplikasi kemudian menawarkan *Tambahkan ke Google Authenticator* (atau QR dan kunci untuk diketik), dan setelah kode
pertamanya cocok Anda langsung masuk. Kode dari bot berlaku 10 menit; nomor lain yang mengirim `!cashflow` hanya
mendapat kode yang selalu ditolak.

### HP hilang atau ganti HP

Ganti HP cukup login di HP baru: HP lama otomatis dicabut. Jika HP hilang, cabut semua HP saat itu juga (tanpa restart):

```bash
docker exec whatsapp-finance-api python -m whatsapp_platform.finance_api.manage cabut-perangkat
```

Jika Google Authenticator ikut hilang (dan tidak dicadangkan ke akun Google), kirim `!cashflow ganti` ke bot. Demi
keamanan, kode baru baru bisa diminta 24 jam kemudian dengan `!cashflow`, lalu pasang seperti langkah 5. Selama
menunggu, authenticator lama tetap berlaku. Jika Anda tidak meminta penggantian itu, kirim `!cashflow batal`.

Jeda 24 jam itu menjaga dari orang yang hanya memegang WhatsApp Anda. Jika Anda bisa masuk ke server, lewati jedanya:

```bash
docker exec whatsapp-finance-api python -m whatsapp_platform.finance_api.manage ganti-authenticator
```

Setelah itu `!cashflow` langsung memberi kode pemasangan, selama 48 jam. Authenticator lama tetap berlaku sampai yang
baru terpasang, dan `!cashflow batal` tetap membatalkan.

### Login terkunci

Setiap 5 kode salah mengunci login, mulai 15 menit dan dua kali lebih lama setiap kali sampai 24 jam. Jika Anda sendiri
yang terkunci (atau orang lain mencoba-coba), buka saat itu juga:

```bash
docker exec whatsapp-finance-api python -m whatsapp_platform.finance_api.manage buka-kunci
```

### Memperbarui dari versi token

Versi sebelumnya memakai satu token. Setelah deploy versi ini, aplikasi lama tidak bisa masuk sampai diperbarui:

1. Jalankan `./scripts/setup_finance_reader.sh` lagi, supaya akun database boleh menulis tabel login.
2. Hapus `FINANCE_API_TOKEN_SHA256` dan `FINANCE_API_TOTP_SECRET` (jika ada) dari `.env.finance-api`, lalu isi
   `FINANCE_API_OWNER_PHONE`.
3. Buat ulang container, lalu pasang aplikasi versi baru dan pasang authenticator seperti langkah 5:

   ```bash
   docker compose --profile finance-api up -d --no-deps --no-build --force-recreate finance-api
   ```

### Memperbarui dari versi authenticator lewat terminal

Jika server sudah memakai `FINANCE_API_TOTP_SECRET`, authenticator itu tidak berlaku lagi setelah deploy versi ini:

1. Jalankan `./scripts/setup_finance_reader.sh` lagi. **Wajib:** tanpa ini akun database tidak boleh membaca tabel
   authenticator yang baru, dan semua login gagal.
2. Hapus `FINANCE_API_TOTP_SECRET` dari `.env.finance-api`, lalu buat ulang container dengan perintah di atas.
3. Pasang ulang sekali lewat `!cashflow` seperti langkah 5 (tanpa jeda 24 jam, karena database belum menyimpan
   authenticator), lalu hapus entri Cashflow lama di Google Authenticator.

### Mematikan API

```bash
docker stop whatsapp-finance-api && docker rm whatsapp-finance-api
mv .env.finance-api .env.finance-api.mati   # supaya deploy.sh tidak menyalakannya lagi
```

---

## 10. Riset Web dengan Hermes

Opsional. Container `hermes` mengerjakan perintah `!agent`: mencari dan membaca halaman web, lalu bot mengirim hasilnya.
Container ini sengaja tidak punya akses ke folder proyek, database, atau port server. Butuh sekitar 400 MB RAM dan
9router di jaringan Docker `hermes-net` (`docker network create hermes-net` jika belum ada).

**1. Siapkan pengaturan**

```bash
cp .env.hermes.example .env.hermes && chmod 600 .env.hermes
openssl rand -hex 32        # isi ke API_SERVER_KEY
nano .env.hermes            # isi juga NINEROUTER_API_KEY
```

Di `.env.docker` tambahkan `AGENT_ENABLED=true` dan `AGENT_API_KEY` dengan nilai yang sama seperti `API_SERVER_KEY`.

**2. Nyalakan**

```bash
docker compose --profile agent up -d --no-deps --wait hermes
docker compose up -d --no-deps app
```

**3. Periksa.** Kirim `!agent siapa presiden pertama Indonesia` ke bot dari nomor admin.

| Gejala | Penyebab |
|---|---|
| Bot diam | `AGENT_ENABLED` atau `AGENT_API_KEY` kosong, atau `!agent` belum terdaftar. Lihat `docker logs whatsapp-platform` |
| "belum diatur dengan benar" | Kunci berbeda, atau Hermes mengaktifkan alat selain `web`; bot sengaja menolak |
| "tidak bisa dihubungi" | Container `hermes` mati: `docker ps`, `docker logs hermes` |

Model, penyedia pencarian, dan batas langkah ada di `docker/hermes/config.yaml`; setelah mengubahnya jalankan
`docker compose --profile agent up -d --no-deps --force-recreate hermes`. Pencarian memakai Exa versi gratis yang
dibatasi; jika sering gagal, isi `EXA_API_KEY` di `.env.hermes`.

---

## ⚠️ Keamanan — Wajib Diperhatikan

> **JANGAN PERNAH** commit file `.env`, `.env.docker`, `.env.postgres`, atau `.env.finance-api` ke Git.  
> Semuanya sudah masuk `.gitignore`.

- Jangan menambahkan `ports` pada `finance-api`, dan jangan memasukkan `postgres` atau `app` ke `shared_network`
- Port PostgreSQL sengaja tidak dibuka. Jangan menambahkan `ports` pada service `postgres`
- Gunakan password yang kuat untuk API Keys
- Set `API_KEY` di `.env.docker`; tanpa itu endpoint `/api/v1/*` ditolak (503)
- Port API di-publish hanya ke `127.0.0.1` secara default. Untuk akses dari luar set `API_BIND=0.0.0.0` di `.env` compose, dan taruh di belakang reverse proxy TLS (HTTP polos mengirim API key tanpa enkripsi)
- Pertimbangkan firewall untuk membatasi akses port `8077` hanya dari IP tertentu
- Rotate API keys secara berkala
