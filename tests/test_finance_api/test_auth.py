"""Login aplikasi seperti bank: nomor + authenticator, satu HP, sesi pendek, penguncian."""

from datetime import timedelta

import pytest
from httpx import AsyncClient
from structlog.testing import capture_logs

from tests.test_finance_api.conftest import OWNER_PHONE, FakeClock, MakeClient, seed_authenticator, sign_in

PHONE = "081234567890"


@pytest.fixture
async def guest(make_client: MakeClient, api_db_url: str) -> AsyncClient:
    """Klien yang belum login (HP baru)."""
    return await make_client(api_db_url, login=False)


async def _login(client: AsyncClient, clock: FakeClock, phone: str = PHONE, code: str | None = None, **extra):
    return await client.post("/v1/auth/login", json={"phone": phone, "code": code or clock.code(), **extra})


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _summary(client: AsyncClient, token: str) -> tuple[int, str | None]:
    response = await client.get("/v1/summary", headers=_bearer(token))
    return response.status_code, response.json().get("error", {}).get("code")


# ── Login ────────────────────────────────────────────────────────────────────


async def test_login_binds_the_phone_and_opens_a_session(guest, clock) -> None:
    response = await _login(guest, clock, device_name="Pixel 8")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"device_token", "access_token", "session"}
    assert body["device_token"] != body["access_token"]
    assert body["session"] == {"idle_timeout_seconds": 300, "expires_at": "2026-12-14T08:30:00+07:00"}
    assert await _summary(guest, body["access_token"]) == (200, None)
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("phone", ["081234567890", "+62 812-3456-7890", "6281234567890", OWNER_PHONE])
async def test_phone_number_formats(guest, clock, phone: str) -> None:
    assert (await _login(guest, clock, phone=phone)).status_code == 200


@pytest.mark.parametrize(
    ("phone", "code_steps"),
    [
        ("081234567899", 0),  # nomor lain
        ("bukan nomor", 0),
        (PHONE, 2),  # kode satu menit lagi
        (PHONE, -2),  # kode satu menit lalu
    ],
)
async def test_wrong_phone_or_code_get_the_same_answer(guest, clock, phone: str, code_steps: int) -> None:
    response = await _login(guest, clock, phone=phone, code=clock.code(code_steps))
    assert response.status_code == 401
    assert response.json() == {"error": {"code": "invalid_credentials", "message": "Nomor atau kode salah."}}
    assert "WWW-Authenticate" not in response.headers


@pytest.mark.parametrize("steps", [-1, 1])
async def test_codes_from_a_slightly_wrong_clock_are_accepted(guest, clock, steps: int) -> None:
    assert (await _login(guest, clock, code=clock.code(steps))).status_code == 200


async def test_a_used_code_cannot_be_replayed(guest, clock) -> None:
    code = clock.code()
    assert (await _login(guest, clock, code=code)).status_code == 200
    assert (await _login(guest, clock, code=code)).json()["error"]["code"] == "invalid_credentials"
    # Kode dari langkah sebelumnya juga tidak boleh dipakai lagi.
    assert (await _login(guest, clock, code=clock.code(-1))).status_code == 401
    clock.advance(seconds=30)
    assert (await _login(guest, clock)).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"phone": PHONE, "code": "12345"},
        {"phone": PHONE, "code": "1234567"},
        {"phone": PHONE, "code": "١٢٣٤٥٦"},  # angka Arab
        {"phone": PHONE, "code": "12 456"},
        {"phone": PHONE},
        {"phone": "", "code": "123456"},
        {"phone": "0" * 33, "code": "123456"},
        {"phone": PHONE, "code": "123456", "device_name": "x" * 61},
        {"phone": PHONE, "code": "123456", "lainnya": 1},
    ],
)
async def test_bad_login_bodies_are_rejected_without_counting(guest, clock, body: dict) -> None:
    for _ in range(6):
        response = await guest.post("/v1/auth/login", json=body)
        assert (response.status_code, response.json()["error"]["code"]) == (422, "invalid_parameter")
    assert (await _login(guest, clock)).status_code == 200, "tidak terkunci"


# ── Penguncian ───────────────────────────────────────────────────────────────


async def test_five_wrong_codes_lock_login_for_fifteen_minutes(guest, clock) -> None:
    wrong = clock.code(5)
    for _ in range(4):
        assert (await _login(guest, clock, code=wrong)).status_code == 401
    locked = await _login(guest, clock, code=wrong)
    assert locked.status_code == 429
    assert locked.json()["error"] == {
        "code": "login_locked",
        "message": "Terlalu banyak percobaan. Coba lagi dalam 15 menit.",
    }
    assert locked.headers["Retry-After"] == "900"

    # Kode yang benar pun ditolak selama terkunci, dan tidak memperpanjang kunci.
    clock.advance(minutes=10)
    still = await _login(guest, clock)
    assert (still.status_code, still.headers["Retry-After"]) == (429, "300")
    clock.advance(minutes=5)
    assert (await _login(guest, clock)).status_code == 200


async def test_success_resets_the_count(guest, clock) -> None:
    wrong = clock.code(5)
    for _ in range(4):
        await _login(guest, clock, code=wrong)
    assert (await _login(guest, clock)).status_code == 200
    for _ in range(4):
        clock.advance(seconds=30)
        assert (await _login(guest, clock, code=clock.code(5))).status_code == 401
    clock.advance(seconds=30)
    assert (await _login(guest, clock)).status_code == 200


async def _fail_until_locked(client: AsyncClient, clock: FakeClock):
    """Lima kode salah; kembalikan jawaban yang kelima (yang mengunci)."""
    wrong = clock.code(5)
    for _ in range(4):
        assert (await _login(client, clock, code=wrong)).status_code == 401
    return await _login(client, clock, code=wrong)


async def test_each_new_lock_lasts_twice_as_long(guest, clock) -> None:
    # Hitungan gagal tidak kembali ke 0 saat terkunci, jadi menebak tidak bisa berlanjut dengan laju tetap.
    expected = [900, 1800, 3600, 7200, 14400, 28800, 57600, 86400, 86400]  # paling lama 24 jam
    for seconds in expected:
        locked = await _fail_until_locked(guest, clock)
        assert (locked.status_code, locked.headers["Retry-After"]) == (429, str(seconds))
        clock.advance(seconds=seconds)
    assert locked.json()["error"]["message"] == "Terlalu banyak percobaan. Coba lagi dalam 24 jam."

    # Login yang berhasil mengembalikan kunci berikutnya ke 15 menit.
    assert (await _login(guest, clock)).status_code == 200
    clock.advance(seconds=30)
    assert (await _fail_until_locked(guest, clock)).headers["Retry-After"] == "900"


def _manage_env(monkeypatch, api_db_url: str) -> None:
    for name, value in {
        "FINANCE_API_DATABASE_URL": api_db_url,
        "FINANCE_API_OWNER_JID": "628111@s.whatsapp.net",
        "FINANCE_API_OWNER_PHONE": OWNER_PHONE,
    }.items():
        monkeypatch.setenv(name, value)


async def test_unlock_login_command(guest, clock, api_db_url, monkeypatch, capsys) -> None:
    from whatsapp_platform.finance_api import manage

    _manage_env(monkeypatch, api_db_url)
    assert await manage.unlock_login(clock=clock) == 0
    assert "tidak sedang terkunci" in capsys.readouterr().out

    assert (await _fail_until_locked(guest, clock)).status_code == 429
    clock.advance(minutes=15)
    assert (await _fail_until_locked(guest, clock)).headers["Retry-After"] == "1800"
    assert await manage.unlock_login(clock=clock) == 0
    assert "Login dibuka" in capsys.readouterr().out
    assert (await _login(guest, clock)).status_code == 200
    clock.advance(seconds=30)
    assert (await _fail_until_locked(guest, clock)).headers["Retry-After"] == "900", "hitungan ikut kembali ke 0"


# ── Satu HP ──────────────────────────────────────────────────────────────────


async def test_logging_in_on_a_new_phone_revokes_the_old_one(client, make_client, api_db_url, clock) -> None:
    old_access = client.headers["Authorization"].removeprefix("Bearer ")
    new_phone = await make_client(api_db_url, login=False)
    clock.advance(seconds=30)
    assert (await _login(new_phone, clock)).status_code == 200

    assert await _summary(client, old_access) == (401, "unauthorized")


async def test_old_device_token_cannot_open_a_session(guest, clock) -> None:
    first = (await _login(guest, clock)).json()
    clock.advance(seconds=30)
    await _login(guest, clock)

    response = await guest.post("/v1/auth/session", headers=_bearer(first["device_token"]))
    assert (response.status_code, response.json()["error"]["code"]) == (401, "unauthorized")
    assert response.headers["WWW-Authenticate"] == "Bearer"


# ── Sesi ─────────────────────────────────────────────────────────────────────


async def test_session_ends_after_five_idle_minutes(guest, clock) -> None:
    access = (await _login(guest, clock)).json()["access_token"]
    clock.advance(minutes=4, seconds=59)
    assert await _summary(guest, access) == (200, None)  # memperpanjang batas diam
    clock.advance(minutes=4, seconds=59)
    assert await _summary(guest, access) == (200, None)
    clock.advance(minutes=5)
    assert await _summary(guest, access) == (401, "session_expired")
    clock.advance(seconds=-1)
    assert await _summary(guest, access) == (401, "session_expired"), "sesi yang berakhir tidak hidup lagi"


async def test_session_ends_after_thirty_minutes_even_when_active(guest, clock) -> None:
    access = (await _login(guest, clock)).json()["access_token"]
    for _ in range(7):
        clock.advance(minutes=4)
        assert await _summary(guest, access) == (200, None)
    clock.advance(minutes=2)
    assert await _summary(guest, access) == (401, "session_expired")


async def test_device_token_opens_a_new_session_after_biometrics(guest, clock) -> None:
    login = (await _login(guest, clock)).json()
    clock.advance(minutes=6)
    assert await _summary(guest, login["access_token"]) == (401, "session_expired")

    response = await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"access_token", "session"}
    assert body["session"]["idle_timeout_seconds"] == 300
    assert await _summary(guest, body["access_token"]) == (200, None)


async def test_one_session_at_a_time(guest, clock) -> None:
    login = (await _login(guest, clock)).json()
    second = (await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))).json()
    assert await _summary(guest, login["access_token"]) == (401, "session_expired")
    assert await _summary(guest, second["access_token"]) == (200, None)


async def test_access_token_cannot_open_sessions_and_device_token_cannot_read(guest, clock) -> None:
    login = (await _login(guest, clock)).json()
    response = await guest.post("/v1/auth/session", headers=_bearer(login["access_token"]))
    assert response.status_code == 401
    assert await _summary(guest, login["device_token"]) == (401, "unauthorized")


async def test_device_unused_for_ninety_days_must_log_in_again(guest, clock) -> None:
    login = (await _login(guest, clock)).json()
    clock.advance(days=89)
    assert (await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))).status_code == 200
    clock.advance(days=90, seconds=1)
    response = await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))
    assert (response.status_code, response.json()["error"]["code"]) == (401, "unauthorized")
    clock.advance(seconds=1)
    assert (await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))).status_code == 401


# ── Kunci dan keluar ─────────────────────────────────────────────────────────


async def test_locking_the_app_ends_the_session_only(guest, clock) -> None:
    login = (await _login(guest, clock)).json()
    response = await guest.delete("/v1/auth/session", headers=_bearer(login["access_token"]))
    assert (response.status_code, response.content) == (204, b"")
    assert await _summary(guest, login["access_token"]) == (401, "session_expired")
    # Mengunci lagi tetap boleh; HP tetap terikat.
    assert (await guest.delete("/v1/auth/session", headers=_bearer(login["access_token"]))).status_code == 204
    assert (await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))).status_code == 200


async def test_signing_out_revokes_the_phone(guest, clock) -> None:
    login = (await _login(guest, clock)).json()
    clock.advance(minutes=10)  # sesi sudah habis pun tetap bisa keluar
    assert (await guest.delete("/v1/auth/device", headers=_bearer(login["access_token"]))).status_code == 204

    assert await _summary(guest, login["access_token"]) == (401, "unauthorized")
    assert (await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))).status_code == 401
    assert (await guest.delete("/v1/auth/device", headers=_bearer(login["access_token"]))).status_code == 401


async def test_an_older_access_token_cannot_sign_out(guest, clock) -> None:
    login = (await _login(guest, clock)).json()
    clock.advance(minutes=1)
    await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))  # buka kunci lagi

    response = await guest.delete("/v1/auth/device", headers=_bearer(login["access_token"]))
    assert (response.status_code, response.json()["error"]["code"]) == (401, "session_expired")
    assert (await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/v1/auth/session"), ("DELETE", "/v1/auth/session"), ("DELETE", "/v1/auth/device")],
)
async def test_session_endpoints_need_a_token(guest, method: str, path: str) -> None:
    for header in ({}, {"Authorization": "Bearer"}, {"Authorization": "Basic x"}, _bearer("tidak-dikenal")):
        response = await guest.request(method, path, headers=header)
        assert (response.status_code, response.json()["error"]["code"]) == (401, "unauthorized")


async def test_login_without_an_enrolled_authenticator_is_invalid(guest, clock, pg_url) -> None:
    from tests.pg import run_sql

    await run_sql(pg_url, "DELETE FROM finance_api_authenticator")

    response = await _login(guest, clock)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"
    assert await run_sql(pg_url, "SELECT failed_attempts FROM finance_api_login_state") == 1


async def test_authenticator_of_another_jid_is_not_accepted(guest, clock, pg_url) -> None:
    await seed_authenticator(pg_url, owner_jid="628999@s.whatsapp.net")

    response = await _login(guest, clock)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


def test_manage_has_no_authenticator_command() -> None:
    from whatsapp_platform.finance_api import manage

    assert not hasattr(manage, "setup_authenticator")
    with pytest.raises(SystemExit):
        manage.main(["authenticator"])


# ── Log dan penyimpanan ──────────────────────────────────────────────────────


async def test_logs_never_contain_phone_code_or_tokens(guest, clock, capfd) -> None:
    with capture_logs() as logs:
        wrong = await _login(guest, clock, code=clock.code(5))
        ok = (await _login(guest, clock, device_name="HP Rahasia")).json()
        await guest.get("/v1/summary", headers=_bearer(ok["access_token"]))
        await guest.delete("/v1/auth/device", headers=_bearer(ok["access_token"]))
    assert wrong.status_code == 401
    outcomes = [entry["outcome"] for entry in logs if entry.get("event") == "Finance API login"]
    assert outcomes == ["invalid", "success"]
    captured = capfd.readouterr()
    written = str(logs) + captured.out + captured.err
    for secret in ("081234567890", OWNER_PHONE, clock.code(), clock.code(5), ok["access_token"], ok["device_token"]):
        assert secret not in written


async def test_only_hashes_are_stored(guest, clock, pg_url) -> None:
    from tests.pg import run_sql

    login = (await _login(guest, clock)).json()
    stored = await run_sql(
        pg_url,
        "SELECT string_agg(d.token_hash || s.token_hash, '') FROM finance_api_devices d "
        "JOIN finance_api_sessions s ON s.device_id = d.id",
    )
    assert login["device_token"] not in stored
    assert login["access_token"] not in stored


async def test_revoke_all_devices_command(guest, clock, api_db_url, monkeypatch, capsys) -> None:
    from whatsapp_platform.finance_api import manage

    login = (await _login(guest, clock)).json()
    _manage_env(monkeypatch, api_db_url)

    assert await manage.revoke_devices() == 0
    assert "1 HP dicabut" in capsys.readouterr().out
    assert await _summary(guest, login["access_token"]) == (401, "unauthorized")
    assert (await guest.post("/v1/auth/session", headers=_bearer(login["device_token"]))).status_code == 401
    clock.advance(seconds=30)
    assert (await _login(guest, clock)).status_code == 200, "bisa login lagi"


async def test_sign_in_helper_matches_the_app_flow(guest, clock) -> None:
    body = await sign_in(guest, clock)
    assert (await guest.get("/v1/filters")).status_code == 200
    assert timedelta(seconds=body["session"]["idle_timeout_seconds"]) == timedelta(minutes=5)
