# Pemasangan Authenticator dari Aplikasi — Rencana Pengerjaan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pemilik memasang Google Authenticator langsung dari aplikasi Cashflow, dibuktikan dengan kode dari bot WhatsApp (`!cashflow`), tanpa terminal.

**Architecture:** Bot membuat kode pemasangan sekali pakai untuk JID pengirim dan mengatur jeda 24 jam untuk ganti authenticator; keduanya disimpan di dua tabel baru. finance-api memeriksa kode itu (`POST /v1/auth/pairing`), memberi rahasia baru, lalu menyimpan authenticator dan mengikat HP setelah kode TOTP pertama cocok (`POST /v1/auth/enroll`). Rahasia authenticator pindah dari `.env` ke database. Aplikasi Flutter mendapat layar `/pasang` dua langkah.

**Tech Stack:** Python 3 / FastAPI / SQLAlchemy async / Alembic / PostgreSQL (repo `whatsapp-assistant`); Flutter 3.44 / Riverpod 3 / go_router / dio, paket baru `url_launcher` dan `qr_flutter` (repo `/Users/ephinu/Project/cashflow`).

**Spec:** `docs/superpowers/specs/2026-12-17-finance-api-authenticator-setup-design.md` (dan `2026-12-17-finance-api-login-design.md` untuk bagian yang tidak berubah).

## Global Constraints

- Tidak pernah mencatat kode pemasangan, rahasia, token, atau nomor di log; kejadian dicatat tanpa isi.
- Kode pemasangan: 6 angka acak dari `secrets`, disimpan SHA-256 hex, berlaku 10 menit, sekali pakai, satu aktif per JID.
- Paling banyak 5 kode per JID per jam (dihitung dari baris `finance_api_pairings` satu jam terakhir).
- Ganti authenticator: kode baru boleh diminta mulai 24 jam setelah `!cashflow ganti`, sampai 72 jam setelahnya.
- Token pemasangan dan rahasia tertunda berlaku 10 menit.
- Salah nomor/kode pemasangan dan salah kode TOTP saat pasang memakai penguncian login yang sama (5 salah → 15 menit, `429 login_locked`). Token pemasangan tak dikenal tidak dihitung.
- Jawaban galat: `{"error": {"code", "message"}}`; salah nomor/kode selalu `401 invalid_credentials` "Nomor atau kode salah."
- Bot hanya menjawab `!cashflow` di chat pribadi; di grup: "Kirim perintah ini lewat chat pribadi."
- Jangan ubah migrasi `q1a2b3c4d5e6`; buat migrasi baru setelahnya.
- Di aplikasi, rahasia dan token pemasangan hanya di memori; tidak disimpan, tidak dicatat.
- Server: `ruff` bersih untuk file yang diubah, `pytest` penuh lulus. Flutter: `flutter analyze` tanpa masalah, `flutter test` lulus.
- Menjalankan test server: `docker compose -f docker-compose.test.yml up -d --wait`, lalu
  `TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/postgres PG_CLIENT_PREFIX="docker exec -i whatsapp-test-db" uv run --extra dev pytest <path>`.

## Review Focus

- Orang lain (JID bukan pemilik) mengirim `!cashflow` lalu mencoba kodenya di aplikasi dengan nomor pemilik → ditolak `invalid_credentials`. Test: Task 4 `test_code_issued_to_another_jid_is_refused`.
- Kode pemasangan dipakai dua kali (mis. dua ketukan "Lanjut") → yang kedua ditolak. Test: Task 4 `test_pairing_code_is_single_use`.
- `!cashflow` dikirim lagi saat permintaan ganti sedang berjalan → jam 24 jam tidak diulang. Test: Task 2 `test_repeated_reset_request_keeps_the_original_time`.
- Pemilik meninggalkan aplikasi ke Google Authenticator di tengah pemasangan → kembali ke layar langkah 2 yang sama, tidak terkunci atau terlempar ke Masuk. Test: Task 6 `test_setup_survives_going_to_background`.
- Authenticator lama tetap bisa dipakai login selama jeda 24 jam, dan berhenti setelah pemasangan baru. Test: Task 4 `test_old_authenticator_works_until_new_one_is_enrolled`.

---

## Repo `whatsapp-assistant` (branch `feat/finance-api-login`)

### Task 1: Tabel, migrasi, dan hak akses

**Files:**
- Modify: `src/whatsapp_platform/infrastructure/database/models.py`
- Create: `alembic/versions/r1a2b3c4d5e6_finance_api_authenticator.py` (down_revision `q1a2b3c4d5e6`)
- Modify: `scripts/setup_finance_reader.sh`, `src/whatsapp_platform/infrastructure/database/import_sqlite.py`
- Create: `src/whatsapp_platform/shared/utils/hashing.py`
- Modify: `src/whatsapp_platform/finance_api/auth.py` (pakai `sha256_hex`)
- Test: `tests/integration/test_migrations.py`, `tests/integration/test_finance_reader_role.py`, `tests/integration/test_import_sqlite.py`

**Interfaces:**
- Produces:
  - `sha256_hex(value: str) -> str` di `shared/utils/hashing.py` (SHA-256 hex dari UTF-8).
  - `FinanceApiAuthenticatorModel` (`finance_api_authenticator`): `id: int` PK (selalu 1, tanpa autoincrement), `owner_jid: SafeString(64)`, `secret: SafeString(64)`, `enrolled_at: UTCDateTime`, `reset_requested_at: UTCDateTime | None`.
  - `FinanceApiPairingModel` (`finance_api_pairings`): `id: SafeString(36)` PK, `jid: SafeString(64)` (indeks `ix_finance_api_pairings_jid`), `code_hash: SafeString(64)`, `created_at`, `expires_at`, `used_at | None`, `cancelled_at | None`, `enrollment_token_hash: SafeString(64) | None` (unik), `pending_secret: SafeString(64) | None`, `enrollment_expires_at | None`.
  - `POSTGRES_ONLY_TABLES` berisi juga `finance_api_authenticator` dan `finance_api_pairings`.

- [ ] **Step 1: Tulis test yang gagal**
  - `test_migrations.py`: `HEAD = "r1a2b3c4d5e6"` (dua tempat).
  - `test_finance_reader_role.py::test_reader_can_finish_pairing_but_not_create_codes`: dalam transaksi `READ WRITE`, reader bisa `UPDATE finance_api_pairings`, `INSERT`/`UPDATE finance_api_authenticator`; `INSERT INTO finance_api_pairings` dan `DELETE` dari kedua tabel ditolak (`permission denied`).
  - `test_import_sqlite.py`: kedua tabel tidak termasuk tabel yang diimpor (ikuti test yang sudah ada untuk tabel login).
- [ ] **Step 2: Jalankan, pastikan gagal** — `pytest tests/integration/test_migrations.py tests/integration/test_finance_reader_role.py tests/integration/test_import_sqlite.py`; gagal karena revisi dan tabel belum ada.
- [ ] **Step 3: Implementasi** — model, migrasi (create/drop kedua tabel + indeks), grant di `setup_finance_reader.sh`:
  `GRANT SELECT, UPDATE ON finance_api_pairings TO finance_reader;` dan
  `GRANT SELECT, INSERT, UPDATE ON finance_api_authenticator TO finance_reader;`
  (pastikan bagian "rerun removes extra privileges" ikut mencabut/menerapkan ulang). Ganti `_hash` di `finance_api/auth.py` dengan `sha256_hex`.
- [ ] **Step 4: Jalankan lagi, pastikan lulus**, termasuk `tests/test_finance_api`.
- [ ] **Step 5: Commit** — `feat(finance-api): tables for authenticator setup via WhatsApp`.

### Task 2: Perintah bot `!cashflow`

**Files:**
- Create: `src/whatsapp_platform/features/cashflow/__init__.py`, `src/whatsapp_platform/features/cashflow/pairing.py`
- Create: `src/whatsapp_platform/features/commands/handlers/cashflow.py`
- Modify: `src/whatsapp_platform/features/commands/__init__.py` (daftarkan handler; `CashflowPairingService(session_factory)` dari container — daftarkan servisnya di `container.py` di dekat wiring finance)
- Test: `tests/test_finance/test_cashflow_pairing.py`, `tests/unit/test_cashflow_command.py`

**Interfaces:**
- Consumes: `FinanceApiAuthenticatorModel`, `FinanceApiPairingModel`, `sha256_hex` (Task 1).
- Produces:
  - Konstanta di `features/cashflow/pairing.py`: `CODE_TTL = timedelta(minutes=10)`, `MAX_CODES_PER_HOUR = 5`, `RESET_DELAY = timedelta(hours=24)`, `RESET_WINDOW = timedelta(hours=72)`.
  - `class PairingOutcome(StrEnum)`: `CODE`, `ALREADY_ENROLLED`, `RESET_REQUESTED`, `RESET_PENDING`, `RESET_CANCELLED`, `NOTHING_TO_CANCEL`, `TOO_MANY`.
  - `@dataclass(frozen=True) class PairingReply`: `outcome: PairingOutcome`, `code: str | None = None`, `available_at: datetime | None = None`.
  - `class CashflowPairingService(session_factory, clock: Callable[[], datetime] = lambda: datetime.now(UTC))` dengan
    `async def request_code(jid: str) -> PairingReply`, `async def request_reset(jid: str) -> PairingReply`, `async def cancel_reset(jid: str) -> PairingReply`.
  - `class CashflowCommandHandler(service: CashflowPairingService)`, `command_name = "cashflow"`, deskripsi "Pasang authenticator aplikasi Cashflow (!cashflow, !cashflow ganti, !cashflow batal)".

Aturan (dari spec bagian 4 dan 10), "terpasang" = baris authenticator ada dengan `owner_jid == jid`:

| Panggilan | Keadaan | Hasil |
|---|---|---|
| `request_code` | belum terpasang, atau ganti diminta ≥24 jam dan <72 jam lalu | `CODE` (+kode); kode aktif lama di-`cancelled_at` |
| `request_code` | terpasang, tanpa permintaan atau permintaan ≥72 jam | `ALREADY_ENROLLED` |
| `request_code` | ganti diminta <24 jam lalu | `RESET_PENDING`, `available_at` = diminta + 24 jam |
| `request_reset` | belum terpasang | sama seperti `request_code` |
| `request_reset` | terpasang, tanpa permintaan aktif (<72 jam) | set `reset_requested_at = now`, `RESET_REQUESTED` + `available_at` |
| `request_reset` | permintaan aktif | sama seperti `request_code` (jam tidak diulang) |
| `cancel_reset` | permintaan aktif | kosongkan `reset_requested_at`, batalkan kode aktif, `RESET_CANCELLED` |
| `cancel_reset` | lainnya | `NOTHING_TO_CANCEL` |
| setiap yang membuat kode | ≥5 baris pairing JID ini dalam 1 jam | `TOO_MANY` |

Pesan bot (handler), tanggal pakai `to_local` dengan format `%d-%m-%Y %H:%M`:
- `CODE`: "Kode pemasangan Cashflow: {kode dengan spasi di tengah, mis. 482 913}\nBerlaku 10 menit. Jangan berikan ke siapa pun."
- `ALREADY_ENROLLED`: "Authenticator sudah terpasang. Untuk menggantinya, kirim !cashflow ganti. Penggantian baru bisa dilakukan 24 jam setelahnya."
- `RESET_REQUESTED`: "Permintaan ganti authenticator dicatat. Mulai {waktu} kirim !cashflow untuk mendapat kode. Bukan Anda? Kirim !cashflow batal."
- `RESET_PENDING`: "Penggantian baru bisa mulai {waktu}. Bukan Anda? Kirim !cashflow batal."
- `RESET_CANCELLED`: "Permintaan ganti authenticator dibatalkan."
- `NOTHING_TO_CANCEL`: "Tidak ada permintaan ganti authenticator."
- `TOO_MANY`: "Terlalu sering, coba lagi nanti."
- Di grup: "Kirim perintah ini lewat chat pribadi." Argumen lain: anggap `!cashflow` tanpa argumen. Prefix dari `settings.command_prefix` (pesan di atas memakai `!`).

- [ ] **Step 1: Tulis test servis yang gagal** (Postgres asli, `async_db_session_factory`, jam palsu):
  `test_first_code_when_nothing_is_enrolled` (6 angka, hash tersimpan, `expires_at` +10 menit),
  `test_new_code_cancels_the_previous_one`, `test_enrolled_owner_gets_no_code`,
  `test_reset_gives_a_code_only_after_24_hours` (23j59m → `RESET_PENDING`; 24j → `CODE`),
  `test_reset_expires_after_72_hours` (→ `ALREADY_ENROLLED`),
  `test_repeated_reset_request_keeps_the_original_time`,
  `test_cancel_clears_the_request_and_unused_codes`,
  `test_sixth_code_within_an_hour_is_refused`,
  `test_other_jid_is_treated_as_not_enrolled` (authenticator milik OWNER, JID lain → `CODE`).
- [ ] **Step 2: Jalankan, pastikan gagal** — `pytest tests/test_finance/test_cashflow_pairing.py` (ImportError).
- [ ] **Step 3: Implementasi servis** — tiap metode satu transaksi; kunci baris authenticator `FOR UPDATE` saat ada. Log `cashflow pairing` dengan `outcome` saja.
- [ ] **Step 4: Tulis test handler** (`tests/unit/test_cashflow_command.py`, servis palsu, ikuti pola `test_command_handlers.py`): pesan tiap outcome persis seperti di atas, `ganti`/`batal` memanggil metode yang benar, grup menolak tanpa memanggil servis.
- [ ] **Step 5: Implementasi handler dan wiring; jalankan kedua test sampai lulus**, plus `tests/unit/test_command_router.py`.
- [ ] **Step 6: Commit** — `feat(bot): !cashflow issues authenticator setup codes`.

### Task 3: Rahasia authenticator dibaca dari database

**Files:**
- Modify: `src/whatsapp_platform/finance_api/settings.py` (hapus `totp_secret`, `_valid_totp_secret`, `totp_key`)
- Modify: `src/whatsapp_platform/finance_api/auth.py` (`FinanceApiAuth(session_factory, owner_phone, owner_jid, clock)`; login membaca `secret` dari `finance_api_authenticator` di transaksi yang sama)
- Modify: `src/whatsapp_platform/finance_api/app.py`, `src/whatsapp_platform/finance_api/manage.py` (hapus `authenticator` dan `setup_authenticator`; `cabut-perangkat` tetap)
- Modify: `.env.finance-api.example`, `docs/CONFIGURATION.md`
- Test: `tests/test_finance_api/conftest.py`, `test_settings.py`, `test_auth.py`

**Interfaces:**
- Consumes: `FinanceApiAuthenticatorModel` (Task 1).
- Produces: fixture/helper di `tests/test_finance_api/conftest.py`:
  `async def seed_authenticator(pg_url: str, secret: str = TOTP_SECRET, owner_jid: str = OWNER) -> None` (tulis baris id=1 lewat akun pemilik database); `make_client` memanggilnya sebelum `sign_in` kecuali `enrolled=False`.

- [ ] **Step 1: Tulis test yang gagal**
  - `test_auth.py::test_login_without_an_enrolled_authenticator_is_invalid` → 401 `invalid_credentials`, dihitung sebagai salah.
  - `test_auth.py::test_authenticator_of_another_jid_is_not_accepted` (baris `owner_jid` lain → 401).
  - `test_settings.py`: `FINANCE_API_TOTP_SECRET` tidak lagi wajib dan diabaikan bila ada; test lama tentang rahasia tidak sah dihapus.
  - Hapus test `setup_authenticator` di manage.
- [ ] **Step 2: Jalankan, pastikan gagal.**
- [ ] **Step 3: Implementasi**; baris authenticator dicocokkan dengan `owner_jid` dari pengaturan. Docs: hapus `FINANCE_API_TOTP_SECRET` dari contoh env dan `CONFIGURATION.md`.
- [ ] **Step 4: Jalankan `pytest tests/test_finance_api` sampai lulus.**
- [ ] **Step 5: Commit** — `refactor(finance-api)!: read the authenticator secret from the database`.

### Task 4: Endpoint `/v1/auth/pairing` dan `/v1/auth/enroll`

**Files:**
- Modify: `src/whatsapp_platform/finance_api/auth.py`, `schemas.py`, `app.py`
- Modify: `DEPLOY.md` (bagian 9: ganti langkah terminal dengan `!cashflow`; HP hilang = `!cashflow ganti`; "Memperbarui": pasang ulang sekali lewat `!cashflow`), `CHANGELOG.md`, `docs/superpowers/specs/2026-12-17-finance-api-login-design.md` (catatan di bagian 4 dan 6 yang menunjuk ke spec baru)
- Test: `tests/test_finance_api/test_enrollment.py`

**Interfaces:**
- Consumes: Task 1 dan 3; `new_secret()`, `provisioning_uri(secret)`, `matching_step()` dari `totp.py`.
- Produces (dipakai aplikasi di Task 6):
  - `POST /v1/auth/pairing` body `PairingRequest{phone: str (1–32), pairing_code: str ^[0-9]{6}$}` → 200 `PairingResponse{enrollment_token: str, secret: str, otpauth_uri: str}`.
  - `POST /v1/auth/enroll` body `EnrollRequest{enrollment_token: str (1–64), code: str ^[0-9]{6}$, device_name: str = ""}` → 200 `LoginResponse` (bentuk sama dengan `/v1/auth/login`).
  - Token pemasangan tak dikenal/kedaluwarsa/sudah dipakai → 401 `enrollment_expired` "Pemasangan kedaluwarsa. Minta kode baru lewat WhatsApp."
  - Di `auth.py`: `@dataclass(frozen=True) class EnrollmentOffer(enrollment_token: str, secret: str, otpauth_uri: str)`; `async def start_enrollment(phone: str, pairing_code: str) -> EnrollmentOffer`; `async def enroll(enrollment_token: str, code: str, device_name: str) -> LoginGrant`; `class EnrollmentExpiredError(Exception)`.

- [ ] **Step 1: Tulis test yang gagal** (kode dibuat lewat `CashflowPairingService` dengan jam yang sama):
  `test_full_setup_logs_in_and_later_login_uses_the_new_secret`,
  `test_wrong_phone_or_pairing_code_get_the_same_answer`,
  `test_code_issued_to_another_jid_is_refused`,
  `test_pairing_code_is_single_use`,
  `test_expired_pairing_code_is_refused` (+10 menit 1 detik),
  `test_cancelled_pairing_code_is_refused`,
  `test_wrong_totp_code_keeps_the_offer_open` (salah sekali, lalu benar → 200),
  `test_enrollment_token_expires_after_ten_minutes`,
  `test_unknown_enrollment_token_does_not_count_toward_lockout`,
  `test_pairing_failures_share_the_login_lockout` (5 salah → 429),
  `test_old_authenticator_works_until_new_one_is_enrolled` (setelah enroll: kode lama 401, `reset_requested_at` kosong),
  `test_enrolling_revokes_other_phones`,
  `test_logs_never_contain_codes_secrets_or_tokens` (ikuti test log di `test_auth.py`; cek kode pemasangan, rahasia, token pemasangan),
  `test_only_hashes_of_pairing_codes_and_enrollment_tokens_are_stored`.
- [ ] **Step 2: Jalankan, pastikan gagal.**
- [ ] **Step 3: Implementasi** — mengikuti pola `login()`: satu transaksi `READ WRITE`, kunci `finance_api_login_state`, galat dilempar setelah commit supaya hitungan tersimpan. `start_enrollment` mencari pairing aktif untuk `owner_jid` pengaturan (bukan dipakai, bukan dibatalkan, belum kedaluwarsa) dan membandingkan hash dengan `secrets.compare_digest`; berhasil → `used_at`, `pending_secret`, `enrollment_token_hash`, `enrollment_expires_at`. `enroll` mengunci baris pairing dan baris authenticator (`FOR UPDATE`, dibuat bila belum ada), cocokkan TOTP dengan `pending_secret`, upsert authenticator (`reset_requested_at = None`), kosongkan `pending_secret`, set `enrollment_expires_at = now` (sekali pakai), simpan `last_totp_step`, reset hitungan salah, lalu `_bind_device`. Log `Finance API enrollment` dengan `outcome` (`offered`, `enrolled`, `invalid`, `expired`) dan `device_id` saja.
- [ ] **Step 4: Jalankan `pytest tests/test_finance_api` lalu seluruh suite; ruff untuk file yang diubah.**
- [ ] **Step 5: Commit** — `feat(finance-api): set up the authenticator from the app`.

---

## Repo `cashflow` (branch baru `feat/authenticator-setup` dari `main`)

### Task 5: API dan controller pemasangan

**Files:**
- Modify: `lib/core/auth/session.dart` (tambah `EnrollmentOffer`)
- Modify: `lib/core/api/finance_api.dart`, `lib/core/auth/auth_controller.dart`
- Test: `test/helpers.dart`, `test/core/auth_controller_test.dart`, `test/core/api_client_test.dart`

**Interfaces:**
- Consumes: endpoint Task 4.
- Produces:
  - `class EnrollmentOffer { final String enrollmentToken, secret, otpauthUri; factory EnrollmentOffer.fromJson(Json json); }` — `toString()` tidak memuat token atau rahasia; `FormatException` bila tidak lengkap.
  - `FinanceApi.startEnrollment({required String phone, required String pairingCode}) -> Future<EnrollmentOffer>` (`POST /v1/auth/pairing`).
  - `FinanceApi.enroll({required String enrollmentToken, required String code, required String deviceName}) -> Future<LoginGrant>` (`POST /v1/auth/enroll`).
  - `AuthController.startEnrollment(String phone, String pairingCode) -> Future<(EnrollmentOffer?, String?)>`: validasi "Masukkan nomor WhatsApp." / "Kode dari bot berisi 6 angka."; 422 → "Periksa lagi nomor dan kodenya."; lainnya pesan server.
  - `AuthController.enroll(EnrollmentOffer offer, String code) -> Future<String?>`: validasi "Kode authenticator berisi 6 angka."; sukses = jalur yang sama dengan `login` (simpan token perangkat, mulai sesi). Ekstrak bagian setelah grant dari `login` ke `_signedIn(LoginGrant grant)`.
  - `FakeFinanceApi` mendapat `onStartEnrollment`, `onEnroll`, daftar `enrollmentStarts`, `enrollments`.

- [ ] **Step 1: Tulis test yang gagal**: `EnrollmentOffer.fromJson` dan `toString`; `startEnrollment` validasi dan peta galat; `enroll` sukses → `AuthStage.unlocked`, token perangkat tersimpan; `enroll` 401 `enrollment_expired` → pesan server, tetap `signedOut`; `api_client_test`: kedua endpoint tidak memicu `onUnauthorized`.
- [ ] **Step 2: Jalankan `flutter test test/core`, pastikan gagal.**
- [ ] **Step 3: Implementasi** (pakai `_client.auth(...)` seperti `login`).
- [ ] **Step 4: `flutter test test/core` lulus.**
- [ ] **Step 5: Commit** — `feat: enrollment API and controller`.

### Task 6: Layar `/pasang`

**Files:**
- Create: `lib/features/auth/ui/setup_screen.dart`
- Modify: `lib/core/router/app_router.dart` (`Routes.pasang = '/pasang'`; `authRedirect` mengizinkan `/pasang` saat `signedOut`, dan dari `/pasang` ke Beranda saat `unlocked`)
- Modify: `lib/features/auth/ui/login_screen.dart` (tautan "Belum memasang authenticator atau ganti HP? Pasang lewat WhatsApp" → `/pasang`)
- Modify: `pubspec.yaml` (`url_launcher`, `qr_flutter`), `android/app/src/main/AndroidManifest.xml` (`<queries>` intent VIEW skema `otpauth`), `ios/Runner/Info.plist` (`LSApplicationQueriesSchemes` berisi `otpauth`)
- Test: `test/features/auth/setup_screen_test.dart`, `test/core/auth_redirect_test.dart`

**Interfaces:**
- Consumes: `AuthController.startEnrollment`, `AuthController.enroll`, `EnrollmentOffer` (Task 5); `AuthScaffold`, `AuthBanner`, `BusyLabel` dari `auth_widgets.dart`.
- Produces: `class SetupScreen extends ConsumerStatefulWidget`; `final otpauthLauncherProvider = Provider<Future<bool> Function(Uri)>` (bawaan `launchUrl` dengan `LaunchMode.externalApplication`) supaya test bisa menggantinya.

Isi layar (teks persis):
- Langkah 1, judul "Pasang authenticator", keterangan "Langkah 1 dari 2". Kolom "Nomor WhatsApp" (sama dengan layar Masuk). Teks "Kirim !cashflow ke bot WhatsApp Anda, lalu ketik kode balasannya." dengan tombol "Salin !cashflow" (snackbar "Disalin."). Kolom "Kode dari bot" (6 angka, kirim otomatis saat lengkap dan nomor terisi). Tombol "Lanjut". Tautan "Kembali ke Masuk".
- Langkah 2, keterangan "Langkah 2 dari 2". Tombol utama "Tambahkan ke Google Authenticator"; bila gagal dibuka: banner "Tidak ada aplikasi authenticator. Pasang Google Authenticator dulu." Teks "Atau pindai QR ini dari HP lain" + `QrImageView` dari `otpauthUri`. Teks "Atau ketik kuncinya:" + rahasia per 4 huruf + tombol "Salin kunci". Kolom "Kode 6 angka dari authenticator" (kirim otomatis). Tombol "Selesai". Galat `enrollment_expired` → kembali ke langkah 1 dengan banner pesan server.
- Penawaran hanya disimpan di `State` layar; tidak ada yang ditulis ke penyimpanan.

- [ ] **Step 1: Tulis test yang gagal**: `authRedirect` (signedOut di `/pasang` → tetap; unlocked di `/pasang` → Beranda; locked di `/pasang` → `/buka`); layar: alur penuh dua langkah sampai unlocked; kode bot salah menampilkan pesan dan mengosongkan kolom; tombol Google Authenticator memanggil launcher dengan `otpauthUri`, dan launcher `false` menampilkan banner; `enrollment_expired` kembali ke langkah 1; `test_setup_survives_going_to_background` (kirim `AppLifecycleState.hidden` lalu `resumed`; masih di langkah 2 dengan kunci yang sama); layar Masuk punya tautan ke `/pasang`.
- [ ] **Step 2: `flutter test test/features/auth test/core/auth_redirect_test.dart`, pastikan gagal.**
- [ ] **Step 3: Implementasi** layar, rute, paket, dan pengaturan platform.
- [ ] **Step 4: `flutter analyze` bersih, `flutter test` seluruhnya lulus, `flutter build apk --release` berhasil (cek waktu file APK, jangan lewat pipe).**
- [ ] **Step 5: Commit** — `feat: set up the authenticator from the app`.
