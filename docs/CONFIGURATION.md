# ⚙️ Configuration Guide — WhatsApp Assistant Platform

Panduan lengkap semua variabel environment yang tersedia untuk mengkonfigurasi WhatsApp Assistant Platform.

Semua konfigurasi dilakukan melalui file `.env` (local development) atau `.env.docker` (production). Salin dari template:

```bash
cp .env.example .env
```

---

## 📋 Daftar Lengkap Environment Variables

### 🔧 Aplikasi Umum

| Variable | Default | Deskripsi |
|---|---|---|
| `APP_NAME` | `whatsapp-platform` | Nama aplikasi (untuk logging) |
| `APP_ENV` | `development` | Environment: `development`, `staging`, `production` |
| `DEBUG` | `false` | Aktifkan debug logging |
| `LOG_LEVEL` | `INFO` | Level log: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `COMMAND_PREFIX` | `!` | Prefix perintah bot (contoh: `!ping`) |

---

### 📱 WhatsApp Session

| Variable | Default | Deskripsi |
|---|---|---|
| `SESSION_NAME` | `default_session` | Nama identifikasi sesi WhatsApp |
| `PAIRING_METHOD` | `qr` | Metode pairing: `qr` (scan QR) atau `code` (pairing code) |
| `PAIRING_PHONE_NUMBER` | _(kosong)_ | Nomor telepon untuk pairing code, format: `628xxxxxxxxxx` |
| `SESSION_WATCHDOG_TIMEOUT_SECONDS` | `300` | Jika WhatsApp terputus lebih lama dari ini (detik), proses keluar dengan kode 1 agar Docker/systemd me-restart bot. Tidak berlaku saat menunggu scan QR/pairing. `0` = nonaktif |

**Catatan:**
- Gunakan `PAIRING_METHOD=qr` untuk scan QR Code di terminal
- Gunakan `PAIRING_METHOD=code` jika QR tidak bisa ditampilkan (e.g. headless server), isi `PAIRING_PHONE_NUMBER`

---

### 💾 Database

| Variable | Default | Deskripsi |
|---|---|---|
| `DATABASE_URL` | _(wajib diisi)_ | `postgresql+asyncpg://user:password@host:5432/database`. Selain PostgreSQL ditolak saat startup |

Skema dibuat dan di-migrasi otomatis saat startup dengan Alembic. Databasenya sendiri harus sudah ada; Docker Compose membuatnya dari `.env.postgres`:

| Variable di `.env.postgres` | Deskripsi |
|---|---|
| `POSTGRES_PASSWORD` | Password akun admin `postgres`, hanya untuk perawatan |
| `APP_DB_PASSWORD` | Password akun `whatsapp_app` yang dipakai bot; sama dengan yang di `DATABASE_URL` |

Sesi login WhatsApp tetap file SQLite milik Neonize di `storage/`.

---

### 🌐 REST API (FastAPI)

| Variable | Default | Deskripsi |
|---|---|---|
| `API_ENABLED` | `true` | Aktifkan REST API server |
| `AI_RATE_LIMIT_PER_USER_MAX_REQUESTS` | `3` | Batas request AI per pengirim di grup per window (0 = nonaktif) |
| `API_HOST` | `127.0.0.1` | Host bind API server (di Docker di-override ke `0.0.0.0` oleh compose) |
| `API_DOCS_ENABLED` | `false` | Buka `/docs`, `/redoc`, `/openapi.json` |
| `API_CORS_ORIGINS` | _(kosong)_ | Origin browser yang diizinkan (comma-separated). Kosong = CORS mati |
| `API_BIND` | `127.0.0.1` | Hanya docker-compose: alamat host untuk publish port API |
| `API_PORT` | `8000` | Port API server (`.env.example` dan docker-compose memakai `8077`) |
| `API_KEY` | _(kosong)_ | Secret key untuk autentikasi `X-API-Key`. Kosong = semua endpoint `/api/v1/*` ditolak (503); `/health` tetap terbuka |

**Endpoints yang tersedia** (jika `API_ENABLED=true`):

| Method | Endpoint | Deskripsi |
|---|---|---|
| `GET` | `/health` | Liveness: proses API hidup |
| `GET` | `/health/ready` | Readiness: 200 hanya jika terhubung ke WhatsApp, selain itu 503 |
| `GET` | `/docs` | Swagger/OpenAPI documentation (hanya jika `API_DOCS_ENABLED=true`) |
| `POST` | `/api/v1/messages/send` | Kirim pesan teks |
| `GET` | `/api/v1/messages/{jid}/history` | Riwayat pesan sebuah chat |
| `GET` | `/api/v1/session` | Status sesi WhatsApp |
| `POST` | `/api/v1/session/disconnect` | Putuskan sesi WhatsApp |

**Contoh request dengan API key:**
```bash
curl -H "X-API-Key: your-secret-key" http://localhost:8077/api/v1/session
```

---

### 📱 API Keuangan (opsional)

Container terpisah untuk aplikasi HP, dengan file sendiri: `.env.finance-api`. Pemasangannya ada di
[DEPLOY.md](../DEPLOY.md#9-api-keuangan-untuk-aplikasi).

| Variable | Deskripsi |
|---|---|
| `FINANCE_API_DATABASE_URL` | Harus memakai akun `finance_reader` yang dibuat `scripts/setup_finance_reader.sh` |
| `FINANCE_API_OWNER_JID` | Pemilik data, misalnya `6281234567890@s.whatsapp.net`. Hanya JID ini yang bisa memasang authenticator lewat `!cashflow` |
| `FINANCE_API_OWNER_PHONE` | Nomor untuk login aplikasi, angka saja dengan kode negara, misalnya `6281234567890` |
| `APP_TIMEZONE` | Harus sama dengan bot (default `Asia/Jakarta`) |

Tidak ada rahasia authenticator di file ini: authenticator dipasang dari aplikasi dengan kode dari bot (`!cashflow`)
dan disimpan di database (lihat [desain pemasangan](superpowers/specs/2026-12-17-finance-api-authenticator-setup-design.md)).

Aplikasi masuk dengan nomor dan kode authenticator, lalu memakai token akses yang berakhir setelah 5 menit diam atau
30 menit (lihat [desain login](superpowers/specs/2026-12-17-finance-api-login-design.md)). Data hanya bisa dibaca
(`GET`) dan butuh `Authorization: Bearer <token akses>`, kecuali `/health`:

| Endpoint | Isi |
|---|---|
| `/v1/summary?month=2026-12` | Saldo, cashflow, tren 6 bulan, kategori, budget, dan 10 transaksi terakhir |
| `/v1/transactions` | Daftar transaksi. Filter: `month`, `account_id`, `category_id`, `type`, `q`, `limit`, `cursor` |
| `/v1/filters` | Pilihan rekening dan kategori |
| `/v1/guides/budget` | Panduan budget di aplikasi: contoh perintah bot yang bisa diketuk. Isinya di `finance_api/guides.py` |
| `/health` | Status database |
| `POST /v1/auth/login`, `POST/DELETE /v1/auth/session`, `DELETE /v1/auth/device` | Login, buka/tutup sesi, keluar |
| `POST /v1/auth/pairing`, `POST /v1/auth/enroll` | Pasang authenticator dengan kode dari bot (`!cashflow`) |

Bentuk jawabannya ada di [dokumen desain](superpowers/specs/2026-12-14-finance-api-design.md#5-isi-api).

---

### 🤖 AI Multi-Provider

Platform mendukung 4 provider AI dengan automatic failover. Cukup isi **minimal 1 provider** untuk mengaktifkan fitur AI.

| Variable | Default | Deskripsi |
|---|---|---|
| `GEMINI_API_KEYS` | _(kosong)_ | API key Gemini (comma-separated untuk multiple keys) |
| `GROQ_API_KEYS` | _(kosong)_ | API key Groq (comma-separated) |
| `OPENROUTER_API_KEYS` | _(kosong)_ | API key OpenRouter (comma-separated) |

**Contoh multiple keys** (untuk key rotation saat rate limit):
```env
GEMINI_API_KEYS="AIzaSy1xxxxx,AIzaSy2xxxxx,AIzaSy3xxxxx"
GROQ_API_KEYS="gsk_1xxxxx,gsk_2xxxxx"
```

#### 9router (Self-Hosted LLM Router)

Untuk pengguna yang menjalankan LLM router sendiri (OpenAI-compatible):

| Variable | Default | Deskripsi |
|---|---|---|
| `NINEROUTER_API_KEYS` | _(kosong)_ | API key 9router (comma-separated) |
| `NINEROUTER_BASE_URL` | _(kosong)_ | Base URL, contoh: `http://192.168.1.100:4000/v1` |
| `NINEROUTER_MODEL_CHAT` | `chat-pool` | Virtual model name untuk chat intent |
| `NINEROUTER_MODEL_TOOLS` | `tools-pool` | Virtual model name untuk tool calling (finance, reminder, memory) |
| `NINEROUTER_MODEL_VISION` | `vision-pool` | Virtual model name untuk vision/image analysis |

---

### 🧠 AI Behaviour & Tuning

| Variable | Default | Deskripsi |
|---|---|---|
| `AI_COOLDOWN_DEFAULT_SECONDS` | `60.0` | Default cooldown saat API key kena rate limit |
| `AI_RATE_LIMIT_MAX_REQUESTS` | `5` | Max request AI per menit per chat |
| `AI_RATE_LIMIT_WINDOW_SECONDS` | `60.0` | Window rate limiting per chat (detik) |
| `AI_CONTEXT_WINDOW_MESSAGES` | `20` | Max pesan dalam konteks LLM |
| `AI_MAX_CONTEXT_CHARS` | `16000` | Max karakter konteks yang dikirim ke LLM |
| `AI_BOT_MENTION_NAME` | _(kosong)_ | Nama bot untuk deteksi @mention di group chat |
| `AI_DEFAULT_ENABLED` | `false` | Chat baru langsung dibalas AI. Default mati: aktifkan per chat dengan `!ai on` agar orang asing tidak memakai kuota |
| `AI_ADMIN_JIDS` | _(kosong)_ | Nomor/JID yang boleh menjalankan `!ai on/off/reset/model/stats` (comma-separated). Kosong = tidak ada yang bisa menjalankan perintah tersebut (nomor bot sendiri juga tidak, karena pesan dari nomor bot diabaikan). `!ai status` tetap terbuka |
| `AI_HTTP_TIMEOUT_SECONDS` | `30.0` | Timeout HTTP request ke AI provider |
| `AI_VISION_ENABLED` | `true` | Analisis gambar: pesan gambar (opsional caption) yang memicu AI dikirim ke model vision (`NINEROUTER_MODEL_VISION`) |
| `AI_IMAGE_MAX_BYTES` | `5242880` | Ukuran maksimum gambar (byte, default 5 MB); gambar lebih besar ditolak dengan pesan ke user |
| `AI_MEMORY_ENABLED` | `true` | Memori jangka panjang per pengguna. Fakta disimpan lewat `!ai ingat` atau kalimat seperti "tolong ingat ya ...", lalu disuntikkan ke system prompt. Scope per (chat, pengirim): memori chat pribadi tidak muncul di grup |
| `AI_MEMORY_MAX_ENTRIES` | `20` | Maksimum catatan memori per pengguna per chat |
| `AI_MEMORY_MAX_CHARS` | `1500` | Maksimum total karakter memori per pengguna per chat (membatasi tambahan token per balasan) |
| `AI_VOICE_ENABLED` | `true` | Voice note yang memicu AI ditranskripsi dengan Groq Whisper lalu diproses seperti pesan teks (termasuk pencatatan keuangan). Butuh `GROQ_API_KEYS`; di grup hanya diproses jika membalas pesan bot |
| `AI_AUDIO_MAX_SECONDS` | `180` | Durasi maksimum voice note (detik); dicek sebelum diunduh |
| `AI_AUDIO_MAX_BYTES` | `10485760` | Ukuran maksimum voice note (byte, default 10 MB) |
| `AI_TRANSCRIPTION_MODEL` | `whisper-large-v3-turbo` | Model transkripsi Groq |
| `AI_TRANSCRIPTION_LANGUAGE` | `id` | Kode bahasa ISO-639-1 untuk transkripsi; kosong = deteksi otomatis |

**Pengaturan history per-intent:**

| Variable | Default | Deskripsi |
|---|---|---|
| `AI_CHAT_HISTORY_LIMIT` | `3` | Jumlah pesan history untuk chat biasa |
| `AI_FINANCE_HISTORY_LIMIT` | `5` | Jumlah pesan history untuk intent finance |

**Pengaturan tool calling:**

| Variable | Default | Deskripsi |
|---|---|---|
| `AI_MAX_TOOL_RESULT_CHARS` | `1000` | Max karakter hasil tool call yang dikirim ke LLM |
| `AI_MAX_TOOL_ITERATIONS` | `3` | Max iterasi agentic loop (tool → LLM → tool) |

**Classifier intent (zona abu-abu):**

Router kata kunci tetap jalur utama (tanpa token). Classifier LLM (~300 token, model chat) hanya dipanggil bila router ragu: pesan obrolan yang mengandung angka atau kata seperti "berapa", "sisa", "abis", atau pesan finance yang tidak cocok dengan sub-tool mana pun. Gagal/timeout = kembali ke router kata kunci.

| Variable | Default | Deskripsi |
|---|---|---|
| `AI_INTENT_CLASSIFIER_ENABLED` | `true` | Aktifkan classifier untuk pesan ambigu |
| `AI_INTENT_CLASSIFIER_TIMEOUT_SECONDS` | `8.0` | Batas waktu classifier (1–30 detik) |

---

## 📝 Contoh Konfigurasi Lengkap

### Development (Minimal)

```env
APP_ENV="development"
DEBUG=true
SESSION_NAME="dev_session"
PAIRING_METHOD="qr"
DATABASE_URL="postgresql+asyncpg://postgres:dev@127.0.0.1:5432/whatsapp"
GEMINI_API_KEYS="your-gemini-key"
```

### Production (Full Feature)

```env
APP_NAME="whatsapp-assistant"
APP_ENV="production"
DEBUG=false
LOG_LEVEL="INFO"

# Session
SESSION_NAME="prod_session"
PAIRING_METHOD="qr"

# Database
DATABASE_URL="postgresql+asyncpg://whatsapp_app:your-db-password@postgres:5432/whatsapp"

# REST API
API_ENABLED=true
API_HOST="0.0.0.0"
API_PORT=8077
API_KEY="your-strong-secret-api-key"

# AI Providers (multiple keys for rotation)
GEMINI_API_KEYS="key1,key2,key3"
GROQ_API_KEYS="key1,key2"
OPENROUTER_API_KEYS="key1"

# AI Behaviour
AI_RATE_LIMIT_MAX_REQUESTS=5
AI_RATE_LIMIT_WINDOW_SECONDS=60
AI_BOT_MENTION_NAME="Nara"
AI_HTTP_TIMEOUT_SECONDS=30

# Command
COMMAND_PREFIX="!"
```

---

## 🔎 Riset Web (`!agent`)

| Variabel | Bawaan | Keterangan |
|---|---|---|
| `AGENT_ENABLED` | `false` | Menyalakan `!agent`. Jika dimatikan, tugas yang tersisa menunggu |
| `AGENT_BASE_URL` | `http://hermes:8642` | Alamat Hermes |
| `AGENT_API_KEY` | kosong | Wajib jika aktif; sama dengan `API_SERVER_KEY` di `.env.hermes` |
| `AGENT_TIMEOUT_MINUTES` | `10` | Batas waktu satu tugas |

Langkah pemasangan ada di [DEPLOY.md](../DEPLOY.md#10-riset-web-dengan-hermes).

---

## ⚠️ Tips Keamanan

1. **Jangan pernah** commit file `.env`, `.env.docker`, atau `.env.postgres` ke Git
2. Gunakan **password yang kuat** untuk API keys
3. Set `API_KEY` untuk proteksi REST API
4. Rotate API keys secara berkala
5. Pertimbangkan firewall untuk membatasi akses port API
