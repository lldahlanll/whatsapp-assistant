# 🤖 WhatsApp Assistant Platform

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![Neonize](https://img.shields.io/badge/whatsapp-Neonize-green.svg)](https://github.com/krypton-byte/neonize)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688.svg)](https://fastapi.tiangolo.com/)
[![Code Style: Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Architecture: Clean](https://img.shields.io/badge/architecture-Clean%20%2B%20DDD-orange.svg)](docs/05_architecture_overview.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Platform **WhatsApp Assistant** production-grade berbasis **Python 3.12+** dan **Neonize**. Dilengkapi **AI Assistant multi-provider**, **manajemen keuangan pribadi**, dan **REST API** — semuanya dibangun dengan prinsip **Clean Architecture** & **DDD**.

---

## ✨ Fitur Utama

### 🤖 AI Assistant (Multi-Provider)
- Balasan otomatis menggunakan AI di private chat & group (mention)
- **4 provider** didukung: **Gemini**, **Groq**, **OpenRouter**, **9router** (self-hosted)
- Automatic failover & key rotation antar provider
- Rate limiting per-chat untuk mencegah abuse
- Konteks percakapan multi-turn dengan history
- Intent routing otomatis: chat, finance, vision
- Support **image/vision analysis** (kirim gambar + pertanyaan)
- Catat pengeluaran dari **foto struk** (chat pribadi): bot menampilkan hasil bacaan, lalu mencatat setelah dikonfirmasi
- **Voice note** — ditranskripsi dengan Groq Whisper lalu diproses seperti pesan teks (butuh `GROQ_API_KEYS`)
- **Memori per pengguna** — AI mengingat fakta yang kamu minta, bisa dilihat dan dihapus kapan saja
- Per-chat model override & konfigurasi

### 💰 Manajemen Keuangan Pribadi
- Catat pemasukan, pengeluaran, dan transfer antar rekening
- Kelola multi-rekening (bank, e-wallet, kas, tabungan, deposito, investasi)
- Budget/anggaran per kategori dengan tracking progress
- Laporan bulanan & ringkasan pengeluaran per kategori
- Riwayat transaksi dengan filter (tanggal, akun, kategori, tipe)
- Edit & hapus transaksi
- **Natural language** — cukup ngobrol dengan AI untuk catat keuangan
- **Command shortcut** — `!finance` untuk akses cepat

### ⏰ Pengingat & Laporan Terjadwal
- Bot mengirim pesan **proaktif** pada waktunya — cukup ngobrol: _"ingetin minum obat tiap hari jam 8"_, _"30 menit lagi ingetin angkat jemuran"_
- Pengulangan: sekali, harian, hari kerja (Sen–Jum), mingguan, bulanan (tanggal 29–31 aman di bulan pendek)
- **Laporan keuangan otomatis**: _"kirim laporan keuangan tiap senin jam 7"_ (chat pribadi saja)
- Aman saat bot mati/WA putus: jadwal sekali jalan dikirim terlambat dengan keterangan, jadwal berulang yang basi (>6 jam) dilewati
- **Command shortcut** — `!pengingat` (daftar), `!pengingat 08:00 harian minum obat`, `!pengingat hapus 2`
- Batas 30 jadwal aktif per pengguna; nonaktifkan dengan `SCHEDULER_ENABLED=false`

### 🔎 Riset Web (`!agent`)
- _"!agent bandingkan 3 VPS murah di Indonesia"_: dikerjakan [Hermes Agent](https://github.com/NousResearch/hermes-agent) di latar belakang, hasil dan sumbernya menyusul. Chat tetap bisa dipakai selama menunggu
- `!agent status`, `!agent batal 12`, `!agent hasil 12`
- Khusus nomor di `AI_ADMIN_JIDS`, di chat pribadi. Opsional; langkahnya di [DEPLOY.md](DEPLOY.md#10-riset-web-dengan-hermes)

### 💰 Kategori Kustom Keuangan
- Tambah kategori pemasukan/pengeluaran sendiri lalu pasang budget-nya: _"tambah kategori pengeluaran Kopi"_, `!finance kategori tambah keluar Kopi`

### 🌐 REST API (FastAPI)
- `GET /health` — Liveness check
- `GET /health/ready` — Readiness: 200 hanya jika terhubung ke WhatsApp
- `POST /api/v1/messages/send` — Kirim pesan teks
- `GET /api/v1/messages/{jid}/history` — Riwayat pesan sebuah chat
- `GET /api/v1/session` — Status sesi WhatsApp
- `POST /api/v1/session/disconnect` — Putuskan sesi WhatsApp
- Semua endpoint `/api/v1/*` butuh header `X-API-Key`; selama `API_KEY` kosong, endpoint tersebut membalas 503
- Swagger docs di `/docs` mati secara default, aktifkan dengan `API_DOCS_ENABLED=true` (jangan di production)
- **API keuangan** terpisah dan hanya-baca untuk aplikasi HP (opsional, lihat [DEPLOY.md](DEPLOY.md#9-api-keuangan-untuk-aplikasi))

### ⚙️ Infrastruktur & DevOps
- **Async-first** — Full `asyncio` untuk performa optimal
- **PostgreSQL 17** dengan **SQLAlchemy 2.0 Async** + **Alembic** auto-migration
- **Structured logging** dengan `structlog`
- **Docker & Docker Compose** siap deploy
- **Graceful shutdown** dengan signal handling (SIGINT/SIGTERM)
- **Dependency Injection** container untuk testabilitas tinggi

---

## 🏗️ Arsitektur

```
┌──────────────────────────────────────────────────────────────────┐
│                      PRESENTATION LAYER                         │
│           (FastAPI REST API)                                    │
├──────────────────────────────────────────────────────────────────┤
│                      FEATURE MODULES (Vertical Slices)          │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌───────────────────┐  │
│  │ Session  │ │Messaging │ │ Commands │ │   AI Assistant    │  │
│  └──────────┘ └──────────┘ └──────────┘ └───────────────────┘  │
│  ┌──────────┐ ┌──────────┐                                      │
│  │ Finance  │ │Scheduler │                                      │
│  └──────────┘ └──────────┘                                      │
├──────────────────────────────────────────────────────────────────┤
│                      APPLICATION LAYER                          │
│       (Use Cases, Event Bus, Feature Registry, AI Reply)        │
├──────────────────────────────────────────────────────────────────┤
│                        DOMAIN LAYER                             │
│   (Entities, Value Objects, Domain Events, Repository Contracts)│
├──────────────────────────────────────────────────────────────────┤
│                     INFRASTRUCTURE LAYER                        │
│  (Neonize Gateway, SQLAlchemy Repos, AI Providers,             │
│   Config, Structured Logging)                                   │
└──────────────────────────────────────────────────────────────────┘
```

---

## ⚡ Quick Start

### Prerequisites
- Python >= 3.12
- [uv](https://github.com/astral-sh/uv) package manager
- Docker & Docker Compose (untuk PostgreSQL, test, dan deployment)

### 1. Clone & Install

```bash
git clone https://github.com/your-org/whatsapp-assistant.git
cd whatsapp-assistant
uv sync
```

### 2. Konfigurasi Environment

```bash
cp .env.example .env
# Edit .env — isi konfigurasi yang diperlukan
```

Konfigurasi minimal:
```env
# Session
SESSION_NAME="my_session"
PAIRING_METHOD="qr"

# Database
DATABASE_URL="postgresql+asyncpg://postgres:dev@127.0.0.1:5432/whatsapp"

# AI (minimal 1 provider)
GEMINI_API_KEYS="your-api-key"
# atau
GROQ_API_KEYS="your-api-key"
# atau
OPENROUTER_API_KEYS="your-api-key"

# Nomor yang boleh menjalankan !ai on/off/reset/model/stats
AI_ADMIN_JIDS="628123456789"
```

> ⚠️ AI mati secara default di setiap chat. Isi `AI_ADMIN_JIDS` dengan nomormu (bukan nomor bot), lalu kirim `!ai on` di chat yang diinginkan.

Database untuk development:
```bash
docker run -d --name whatsapp-dev-db -p 127.0.0.1:5432:5432 \
  -e POSTGRES_PASSWORD=dev -e POSTGRES_DB=whatsapp postgres:17
```

> 📖 Lihat [docs/CONFIGURATION.md](docs/CONFIGURATION.md) untuk penjelasan lengkap semua variabel environment.

### 3. Jalankan Aplikasi

```bash
uv run python -m whatsapp_platform
```

Scan **QR Code** yang muncul di terminal menggunakan WhatsApp → **Perangkat Tertaut** → **Tambah Perangkat**.

### 4. Tes Koneksi

Kirim pesan ke nomor WhatsApp yang terhubung:
```
!ping
```
Bot akan membalas `🏓 Pong!` jika berhasil.

---

## 📖 Daftar Perintah (Commands)

Semua perintah diawali dengan prefix `!` (bisa dikustomisasi via `COMMAND_PREFIX`).

### Umum

| Perintah | Deskripsi |
|---|---|
| `!ping` | Cek apakah bot aktif |
| `!help` | Tampilkan daftar semua perintah |
| `!status` | Info sistem: uptime, memory, Python version, OS |

### AI Assistant

| Perintah | Deskripsi |
|---|---|
| `!ai on` | Aktifkan AI auto-reply di chat ini 🔒 |
| `!ai off` | Nonaktifkan AI auto-reply 🔒 |
| `!ai status` | Cek status AI & model yang digunakan |
| `!ai reset` | Reset konteks percakapan AI 🔒 |
| `!ai model <nama>` | Ganti model AI per-chat 🔒 |
| `!ai stats` | Statistik penggunaan LLM (daily counters, key pool) 🔒 |
| `!ai memori` | Lihat hal yang diingat AI tentangmu di chat ini |
| `!ai ingat <fakta>` | Minta AI mengingat sesuatu (nama panggilan, preferensi, dll.) |
| `!ai lupa <nomor\|teks\|semua>` | Hapus memori AI milikmu |

> 🔒 Khusus nomor yang terdaftar di `AI_ADMIN_JIDS`.

### Keuangan (`!finance`)

| Perintah | Contoh | Deskripsi |
|---|---|---|
| `!finance masuk` | `!finance masuk 5jt gaji` | Catat pemasukan |
| `!finance keluar` | `!finance keluar 50rb makan siang` | Catat pengeluaran |
| `!finance transfer` | `!finance transfer 100rb BCA BRI` | Transfer antar rekening |
| `!finance saldo` | `!finance saldo` | Lihat semua saldo |
| `!finance riwayat` | `!finance riwayat 10` | Riwayat transaksi terakhir |
| `!finance laporan` | `!finance laporan 10` | Laporan bulanan (bulan ke-10) |
| `!finance rekening` | `!finance rekening` | Daftar rekening |
| `!finance rekening baru` | `!finance rekening baru GoPay ewallet 200rb` | Buat rekening baru |
| `!finance rekening hapus` | `!finance rekening hapus BCA` | Hapus rekening |
| `!finance budget` | `!finance budget makan 1jt` | Atur budget kategori |
| `!finance budget hapus` | `!finance budget hapus makan` | Hapus budget kategori |
| `!finance kategori` | `!finance kategori tambah keluar Kopi` | Lihat, tambah, atau hapus kategori |
| `!finance dihapus` | `!finance dihapus 10` | Riwayat data yang pernah dihapus |
| `!finance reset` | `!finance reset` | Preview/reset semua data |

> 💡 **Atau cukup ngobrol natural** (jika AI aktif): _"catat pengeluaran 50rb buat makan siang"_, _"berapa saldo aku?"_, _"laporan keuangan bulan ini"_

---

## 🐳 Deploy dengan Docker

```bash
# 1. Salin dan isi konfigurasi production
cp .env.example .env.docker
cp .env.postgres.example .env.postgres
nano .env.postgres .env.docker

# 2. Build & jalankan
docker-compose up -d --build

# 3. Lihat QR code untuk pairing
docker-compose logs -f app

# 4. Verifikasi
curl http://localhost:8077/health
```

> 📖 Lihat [DEPLOY.md](DEPLOY.md) untuk panduan deployment lengkap.

---

## 🧪 Testing

```bash
# Test memakai PostgreSQL sungguhan
docker compose -f docker-compose.test.yml up -d --wait
export TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/postgres
export PG_CLIENT_PREFIX="docker exec -i whatsapp-test-db"

# Jalankan semua test
uv run pytest

# Dengan coverage
uv run pytest --cov=whatsapp_platform

# Linting & formatting
uv run ruff check .

# Type checking
uv run mypy src
```

---

## 📂 Struktur Proyek

```
whatsapp-assistant/
├── src/whatsapp_platform/
│   ├── domain/                # Entities, Value Objects, Events, Contracts
│   ├── application/           # Use Cases, Event Bus, Feature Registry
│   ├── features/
│   │   ├── session/           # WhatsApp session lifecycle
│   │   ├── messaging/         # Auto-persist messages & conversations
│   │   ├── commands/          # Command router & handlers
│   │   ├── ai/                # AI auto-reply handler & config
│   │   ├── finance/           # Personal finance service
│   │   └── scheduler/         # Pengingat & laporan terjadwal
│   ├── infrastructure/
│   │   ├── ai/                # AI providers (Gemini, Groq, OpenRouter, 9router)
│   │   ├── neonize/           # WhatsApp gateway adapter
│   │   ├── database/          # SQLAlchemy repos & Alembic migrations
│   │   ├── finance/           # Finance tool schemas & executor
│   │   ├── config/            # Pydantic Settings
│   │   └── logging/           # Structured logging
│   ├── presentation/
│   │   └── api/               # FastAPI REST endpoints
│   ├── shared/                # Utilitas bersama (zona waktu, media)
│   ├── container.py           # DI Container wiring
│   └── app.py                 # Application lifecycle runner
├── docs/                      # 28+ dokumen teknis
├── tests/                     # Unit & integration tests
├── alembic/                   # Database migrations
├── docker-compose.yml
├── Dockerfile
├── DEPLOY.md                  # Panduan deployment
├── CONTRIBUTING.md            # Panduan kontribusi
├── CHANGELOG.md               # Catatan perubahan
└── pyproject.toml
```

---

## 📚 Dokumentasi Lengkap

| Kategori | Dokumen |
|---|---|
| **Visi & Produk** | [Product Vision](docs/01_product_vision.md) · [Domain Glossary](docs/02_domain_glossary.md) · [PRD](docs/04_prd.md) |
| **Arsitektur** | [Architecture Overview](docs/05_architecture_overview.md) · [Tech Stack](docs/06_tech_stack.md) · [C4 Diagrams](docs/09_c4_diagrams.md) |
| **Spesifikasi** | [SRS](docs/11_srs.md) · [Feature Specs](docs/12_feature_specifications.md) · [Event Catalog](docs/14_event_catalog.md) |
| **Konfigurasi** | [Configuration Guide](docs/CONFIGURATION.md) |
| **Quality** | [Coding Standards](docs/18_coding_standards.md) · [Testing Strategy](docs/18_testing_strategy.md) |
| **Deployment** | [Deploy Checklist](DEPLOY.md) · [CI/CD Pipeline](docs/20_cicd_pipeline.md) |
| **Kontribusi** | [Contributing Guide](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) |

---

## 🛡️ Keamanan

- API key disimpan di `.env` (tidak di-commit ke git)
- REST API dilindungi `X-API-Key` authentication
- AI rate limiting per-chat untuk mencegah abuse
- Per-chat privacy notice saat AI diaktifkan

---

## 📄 License

MIT License. See [LICENSE](LICENSE) for details.
