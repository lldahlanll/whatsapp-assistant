# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Riset web `!agent`:** pertanyaan dikerjakan Hermes Agent di container terisolasi yang hanya punya alat web, lalu
  hasil dan sumbernya dikirim ke chat. Khusus admin, chat pribadi. Opsional; langkahnya di DEPLOY.md bagian 10.
  Selama riset berjalan, chat menampilkan "sedang mengetik...".
- **API keuangan hanya-baca** untuk aplikasi HP (`whatsapp-finance-api`): container terpisah dengan akun database yang
  hanya bisa membaca tabel finance dan token sendiri. Opsional; langkahnya di DEPLOY.md bagian 9.
- `GET /v1/summary` memuat `income_categories`: pemasukan per kategori untuk bulan yang diminta, berbentuk sama dengan
  `categories`.
- **Login aplikasi Cashflow seperti aplikasi bank (BREAKING untuk API keuangan):** nomor WhatsApp + kode authenticator
  (TOTP) mengikat satu HP; setelah itu aplikasi membuka sesi lewat biometrik. Sesi berakhir setelah 5 menit diam atau
  30 menit, login dikunci setelah 5 kali salah (15 menit, lalu dua kali lebih lama setiap kali sampai 24 jam; dibuka
  dengan `manage buka-kunci`), dan login di HP lain mencabut HP sebelumnya.
  `FINANCE_API_TOKEN_SHA256` dan `scripts/finance_api_token.sh` dihapus; isi `FINANCE_API_OWNER_PHONE`, lalu jalankan
  ulang `setup_finance_reader.sh`. Langkahnya di DEPLOY.md bagian 9.
- **Authenticator dipasang dari aplikasi, dibuktikan lewat WhatsApp:** kirim `!cashflow` ke bot untuk kode pemasangan
  10 menit, lalu aplikasi menawarkan *Tambahkan ke Google Authenticator*. Ganti authenticator lewat `!cashflow ganti`
  ditunda 24 jam (batalkan dengan `!cashflow batal`). Endpoint baru `POST /v1/auth/pairing` dan `/v1/auth/enroll`.
  `FINANCE_API_TOTP_SECRET` dan perintah `manage authenticator` dihapus; authenticator yang dibuat lewat terminal harus
  dipasang ulang sekali.
- `GET /v1/guides/budget`: panduan budget untuk aplikasi HP (judul, contoh perintah bot, catatan). Isinya dari server,
  jadi panduan di aplikasi ikut berubah saat bot di-deploy.
- `manage ganti-authenticator`: pemilik yang bisa masuk ke server mengganti authenticator tanpa menunggu 24 jam;
  setelahnya `!cashflow` langsung memberi kode pemasangan. Langkahnya di DEPLOY.md bagian 9.

### Changed
- Status mengetik diperbarui tiap 10 detik, jadi tidak hilang saat balasan AI membutuhkan waktu lama.
- Aplikasi HP berganti nama menjadi **Fluxa**. Balasan `!cashflow` kini menulis "Kode pemasangan Fluxa", dan
  authenticator yang baru dipasang tercatat sebagai *Fluxa* di Google Authenticator. Authenticator lama tetap bekerja
  dengan nama Cashflow; perintah `!cashflow` tidak berubah.
- **Database bot pindah dari SQLite ke PostgreSQL 17 (BREAKING)**. `DATABASE_URL` wajib
  `postgresql+asyncpg://...`, `AI_DATABASE_PATH` dihapus, dan data AI kini satu database dengan data lain.
  Data lama dipindah dengan `python -m whatsapp_platform.infrastructure.database.import_sqlite`; langkahnya ada di
  DEPLOY.md. Sesi login WhatsApp tidak berubah.
- Backup memakai `pg_dump` (`whatsapp-<waktu>.dump`). Salinan `backup_offsite.sh` yang dipakai cron harus diperbarui.
- `scripts/reconcile_finance.py` membaca `DATABASE_URL`, tidak lagi menerima path file.

### Fixed
- **Putus-sambung WhatsApp yang berlipat ganda**: setiap event terputus memulai proses sambung ulang baru, dan setiap
  percobaan membuat klien WhatsApp baru untuk sesi yang sama. Kini hanya ada satu klien dan satu proses.
- Transfer berlawanan, edit+hapus, dan reset yang bersamaan tidak lagi deadlock atau menghasilkan saldo salah.
- Galat database tidak lagi dikirim mentah ke chat atau LLM.
- `reset_finance.sh --jid` hanya menghapus data pemilik yang diminta.
- **Bot tidak lagi mati diam-diam saat WhatsApp terputus**: watchdog koneksi membuat proses keluar dengan
  kode 1 jika WhatsApp terputus lebih dari `SESSION_WATCHDOG_TIMEOUT_SECONDS` (default 300 detik), sehingga
  Docker/systemd me-restart bot. Menunggu scan QR/pairing tidak dihitung. Sebelumnya reconnect menyerah
  setelah ±1 menit, tapi proses tetap hidup sehingga tidak pernah di-restart.
- `GET /health/ready` kini mengembalikan 503 jika WhatsApp tidak terhubung; `docker-compose.yml` punya
  `healthcheck` yang memakainya.

### Added
- **Memori AI per pengguna**: fakta yang diminta diingat (lewat `!ai ingat <fakta>` atau kalimat seperti
  "tolong ingat ya ...", "panggil aku ...") disimpan di database (`ai_user_memory`) dan disuntikkan ke system prompt.
  Scope per (chat, pengirim), dibatasi jumlah/karakter, dan teks berisi instruksi ke AI ditolak.
  Perintah baru: `!ai memori`, `!ai ingat`, `!ai lupa <nomor|teks|semua>`. Tool LLM: `memory_save`, `memory_forget`.
- **Voice note**: voice note yang memicu AI ditranskripsi dengan Groq Whisper (key pool terpisah dari chat)
  lalu diproses seperti pesan teks, termasuk pencatatan keuangan. Batas durasi/ukuran dicek sebelum mengunduh.

## [0.1.0] - 2026-08-07

### Added
- **Core Clean Architecture & DDD Framework**:
  - Domain Entities: `Session`, `Message`, `Conversation`, `Contact`.
  - Value Objects: `JID`, `SessionStatus`, `MessageStatus`, `MessageContent` (`TextContent`, `MediaContent`), `BotCommand`.
  - Domain Events: `SessionConnected`, `SessionDisconnected`, `SessionQRCodeReceived`, `SessionPairStatusReceived`, `MessageReceived`, `MessageSent`, `MessageDelivered`, `MessageRead`, `CommandReceived`, `CommandExecuted`, `CommandFailed`.
  - Interfaces & Exception Hierarchy (`DomainException`, `GatewayException`, etc.).
- **Application & Event Bus**:
  - `IEventBus` and `EventBus` (in-memory async event bus with exception isolation).
  - `FeatureRegistry` lifecycle orchestrator (`IFeatureModule`).
  - Use Cases: `SendMessageUseCase`, `ReceiveMessageUseCase`.
- **Infrastructure & Database Persistence**:
  - SQLAlchemy 2.0 Async ORM models (`SessionModel`, `MessageModel`, `ConversationModel`, `ContactModel`) and Alembic DB migrations for SQLite storage.
  - Repositories: `SessionRepository`, `MessageRepository`, `ConversationRepository`, `ContactRepository`.
  - Config management with `pydantic-settings` v2 (`Settings`) supporting `.env`.
  - Structured logging with `structlog`.
  - `NeonizeGateway` adapter bridging background thread event loop of `neonize` engine to domain events and asyncio bus.
- **Vertical Slice Features**:
  - `SessionFeature`: WhatsApp connection lifecycle, QR pairing, and event bus injection.
  - `MessagingFeature`: Auto-persistence of incoming/outgoing messages and `Conversation` aggregate updates.
  - `CommandsFeature`: `CommandRouter` and built-in command handlers (`!ping`, `!help`, `!echo`, `!info`, `!group`).
  - `MediaProcessor`: PDF text extraction, Image OCR, Audio transcription fallback pipeline.
- **Test Suite**:
  - Full test suite with 102 passing unit and integration tests (`pytest`, `pytest-asyncio`).
  - Mocks for `IMessagingGateway` and `IEventBus`.
- **Application Lifecycle**:
  - `Application` runner in `app.py` with DI container wiring (`Container`) and graceful signal handling (SIGINT/SIGTERM).

## [0.0.1] - 2026-08-03

### Added
- Complete pre-coding technical documentation suite (28 documents).
- Clean Architecture, DDD, and Feature-Based project structural plan.
- Specifications for Neonize gateway integration, event catalog, and session lifecycle.
