"""Memasang authenticator dari aplikasi dengan kode dari bot (`!cashflow`)."""

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from structlog.testing import capture_logs

from tests.pg import run_sql
from tests.test_finance_api.conftest import OTHER, OWNER, TOTP_SECRET, FakeClock, MakeClient, manage_env
from whatsapp_platform.features.cashflow.pairing import CashflowPairingService, PairingOutcome
from whatsapp_platform.finance_api.totp import code_at, decode_secret, time_step

PHONE = "081234567890"


@pytest.fixture
async def guest(make_client: MakeClient, api_db_url: str) -> AsyncClient:
    return await make_client(api_db_url, login=False)


@pytest.fixture
def bot(async_db_session_factory, clock: FakeClock) -> CashflowPairingService:
    return CashflowPairingService(async_db_session_factory, clock=clock)


@pytest.fixture
async def unenrolled(api_db_url: str, pg_url: str) -> None:
    """Belum ada authenticator: pemasangan pertama."""
    await run_sql(pg_url, "DELETE FROM finance_api_authenticator")


async def _bot_code(bot: CashflowPairingService, jid: str = OWNER) -> str:
    reply = await bot.request_code(jid)
    assert reply.outcome is PairingOutcome.CODE and reply.code
    return reply.code


async def _pair(client: AsyncClient, code: str, phone: str = PHONE):
    return await client.post("/v1/auth/pairing", json={"phone": phone, "pairing_code": code})


async def _enroll(client: AsyncClient, token: str, code: str, **extra):
    return await client.post("/v1/auth/enroll", json={"enrollment_token": token, "code": code, **extra})


def _totp(secret: str, clock: FakeClock, steps: int = 0) -> str:
    return code_at(decode_secret(secret), time_step(clock.now) + steps)


def _error(response) -> str:
    return response.json()["error"]["code"]


async def _offer(guest: AsyncClient, bot: CashflowPairingService) -> dict:
    response = await _pair(guest, await _bot_code(bot))
    assert response.status_code == 200, response.text
    return response.json()


async def _login(client: AsyncClient, code: str):
    return await client.post("/v1/auth/login", json={"phone": PHONE, "code": code})


@pytest.mark.usefixtures("unenrolled")
async def test_full_setup_logs_in_and_later_login_uses_the_new_secret(guest, bot, clock) -> None:
    offer = await _offer(guest, bot)
    uri = urlparse(offer["otpauth_uri"])
    assert (uri.scheme, uri.netloc) == ("otpauth", "totp")
    assert parse_qs(uri.query)["secret"] == [offer["secret"]]

    enrolled = await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock), device_name="Android")

    assert enrolled.status_code == 200, enrolled.text
    body = enrolled.json()
    assert set(body) == {"device_token", "access_token", "session"}
    assert (
        await guest.get("/v1/summary", headers={"Authorization": f"Bearer {body['access_token']}"})
    ).status_code == 200
    clock.advance(seconds=30)
    assert (await _login(guest, _totp(TOTP_SECRET, clock))).status_code == 401
    assert (await _login(guest, _totp(offer["secret"], clock))).status_code == 200


@pytest.mark.usefixtures("unenrolled")
@pytest.mark.parametrize("wrong", ["phone", "code"])
async def test_wrong_phone_or_pairing_code_get_the_same_answer(guest, bot, wrong: str) -> None:
    code = await _bot_code(bot)
    if wrong == "phone":
        response = await _pair(guest, code, phone="081299999999")
    else:
        response = await _pair(guest, f"{(int(code) + 1) % 10**6:06d}")

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "invalid_credentials", "message": "Nomor atau kode salah."}}


@pytest.mark.usefixtures("unenrolled")
async def test_code_issued_to_another_jid_is_refused(guest, bot) -> None:
    response = await _pair(guest, await _bot_code(bot, OTHER))
    assert response.status_code == 401
    assert _error(response) == "invalid_credentials"


@pytest.mark.usefixtures("unenrolled")
async def test_pairing_code_is_single_use(guest, bot) -> None:
    code = await _bot_code(bot)
    assert (await _pair(guest, code)).status_code == 200
    assert (await _pair(guest, code)).status_code == 401


@pytest.mark.usefixtures("unenrolled")
async def test_expired_pairing_code_is_refused(guest, bot, clock) -> None:
    code = await _bot_code(bot)
    clock.advance(minutes=10, seconds=1)
    assert (await _pair(guest, code)).status_code == 401


@pytest.mark.usefixtures("unenrolled")
async def test_cancelled_pairing_code_is_refused(guest, bot) -> None:
    first = await _bot_code(bot)
    second = await _bot_code(bot)  # kode baru membatalkan yang lama
    assert (await _pair(guest, first)).status_code == 401
    assert (await _pair(guest, second)).status_code == 200


@pytest.mark.usefixtures("unenrolled")
async def test_wrong_totp_code_keeps_the_offer_open(guest, bot, clock) -> None:
    offer = await _offer(guest, bot)

    wrong = await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock, 5))
    assert wrong.status_code == 401
    assert _error(wrong) == "invalid_credentials"

    assert (await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))).status_code == 200


@pytest.mark.usefixtures("unenrolled")
async def test_enrollment_token_expires_after_ten_minutes(guest, bot, clock) -> None:
    offer = await _offer(guest, bot)
    clock.advance(minutes=10, seconds=1)

    response = await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))

    assert response.status_code == 401
    assert response.json()["error"] == {
        "code": "enrollment_expired",
        "message": "Pemasangan kedaluwarsa. Minta kode baru lewat WhatsApp.",
    }


@pytest.mark.usefixtures("unenrolled")
async def test_enrollment_token_is_single_use(guest, bot, clock) -> None:
    offer = await _offer(guest, bot)
    assert (await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))).status_code == 200
    clock.advance(seconds=30)

    again = await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))

    assert again.status_code == 401
    assert _error(again) == "enrollment_expired"


async def test_unknown_enrollment_token_does_not_count_toward_lockout(guest, clock) -> None:
    for _ in range(6):
        response = await _enroll(guest, "token-yang-tidak-ada", "123456")
        assert _error(response) == "enrollment_expired"
    clock.advance(seconds=30)
    assert (await _login(guest, _totp(TOTP_SECRET, clock))).status_code == 200


@pytest.mark.usefixtures("unenrolled")
async def test_pairing_failures_share_the_login_lockout(guest, bot, clock) -> None:
    code = await _bot_code(bot)
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    answers = [(await _pair(guest, wrong)).status_code for _ in range(5)]

    assert answers == [401, 401, 401, 401, 429]
    assert (await _pair(guest, code)).status_code == 429
    assert (await _login(guest, "123456")).status_code == 429


async def test_old_authenticator_works_until_new_one_is_enrolled(guest, bot, clock, pg_url) -> None:
    assert (await bot.request_reset(OWNER)).outcome is PairingOutcome.RESET_REQUESTED
    clock.advance(hours=24)
    offer = await _offer(guest, bot)
    assert (await _login(guest, _totp(TOTP_SECRET, clock))).status_code == 200, "lama masih berlaku"

    clock.advance(seconds=30)
    assert (await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))).status_code == 200

    clock.advance(seconds=30)
    assert (await _login(guest, _totp(TOTP_SECRET, clock))).status_code == 401
    assert await run_sql(pg_url, "SELECT reset_requested_at IS NULL FROM finance_api_authenticator") is True


@pytest.mark.usefixtures("unenrolled")
async def test_enrolling_revokes_other_phones(guest, make_client, api_db_url, bot, clock, pg_url) -> None:
    await run_sql(pg_url, f"INSERT INTO finance_api_authenticator VALUES (1, '{OWNER}', '{TOTP_SECRET}', now(), NULL)")  # noqa: S608
    old_phone = await make_client(api_db_url)
    await run_sql(pg_url, "DELETE FROM finance_api_authenticator")
    offer = await _offer(guest, bot)

    assert (await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))).status_code == 200

    response = await old_phone.get("/v1/summary")
    assert response.status_code == 401
    assert _error(response) == "unauthorized"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/v1/auth/pairing", {"phone": PHONE, "pairing_code": "12345"}),
        ("/v1/auth/pairing", {"phone": PHONE, "pairing_code": "١٢٣٤٥٦"}),
        ("/v1/auth/pairing", {"phone": PHONE, "pairing_code": "123456", "extra": 1}),
        ("/v1/auth/enroll", {"enrollment_token": "", "code": "123456"}),
        ("/v1/auth/enroll", {"enrollment_token": "t" * 65, "code": "123456"}),
        ("/v1/auth/enroll", {"enrollment_token": "t", "code": "12345a"}),
    ],
)
async def test_bad_bodies_are_rejected(guest, path: str, body: dict) -> None:
    response = await guest.post(path, json=body)
    assert response.status_code == 422
    assert _error(response) == "invalid_parameter"


@pytest.mark.usefixtures("unenrolled")
async def test_logs_never_contain_codes_secrets_or_tokens(guest, bot, clock, capfd) -> None:
    code = await _bot_code(bot)
    with capture_logs() as logs:
        await _pair(guest, f"{(int(code) + 1) % 10**6:06d}")
        offer = (await _pair(guest, code)).json()
        totp = _totp(offer["secret"], clock)
        body = (await _enroll(guest, offer["enrollment_token"], totp, device_name="HP Rahasia")).json()
    outcomes = [entry["outcome"] for entry in logs if entry.get("event") == "Finance API enrollment"]
    assert outcomes == ["invalid", "offered", "enrolled"]
    captured = capfd.readouterr()
    written = str(logs) + captured.out + captured.err
    for secret in (code, offer["secret"], offer["enrollment_token"], totp, body["access_token"], body["device_token"]):
        assert secret not in written


@pytest.mark.usefixtures("unenrolled")
async def test_only_hashes_of_pairing_codes_and_enrollment_tokens_are_stored(guest, bot, clock, pg_url) -> None:
    code = await _bot_code(bot)
    offer = (await _pair(guest, code)).json()
    assert (await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))).status_code == 200

    stored = await run_sql(
        pg_url, "SELECT code_hash || enrollment_token_hash || coalesce(pending_secret, '-') FROM finance_api_pairings"
    )
    assert code not in stored
    assert offer["enrollment_token"] not in stored
    assert stored.endswith("-"), "rahasia tertunda dihapus setelah dipasang"


async def _extra_offer(pg_url: str, token_hash: str, secret: str = TOTP_SECRET) -> None:
    """Penawaran kedua yang masih hidup, seperti bila bot pernah memberi dua kode yang sama-sama ditukar."""
    await run_sql(
        pg_url,
        "INSERT INTO finance_api_pairings (id, jid, code_hash, created_at, expires_at, used_at, "  # noqa: S608
        "enrollment_token_hash, pending_secret, enrollment_expires_at) VALUES ('extra', "
        + f"'{OWNER}', 'x', now(), now(), now(), '{token_hash}', '{secret}', now() + interval '1 day')",
    )


@pytest.mark.usefixtures("unenrolled")
async def test_enrolling_voids_every_other_offer(guest, bot, clock, pg_url) -> None:
    from whatsapp_platform.shared.utils.hashing import sha256_hex

    offer = await _offer(guest, bot)
    await _extra_offer(pg_url, sha256_hex("token-kedua"))
    assert (await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))).status_code == 200
    clock.advance(seconds=30)

    second = await _enroll(guest, "token-kedua", _totp(TOTP_SECRET, clock))

    assert second.status_code == 401
    assert _error(second) == "enrollment_expired"


async def test_cancel_after_pairing_stops_the_replacement(guest, bot, clock) -> None:
    await bot.request_reset(OWNER)
    clock.advance(hours=24)
    offer = await _offer(guest, bot)

    await bot.cancel_reset(OWNER)

    response = await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))
    assert response.status_code == 401
    assert _error(response) == "enrollment_expired"
    clock.advance(seconds=30)
    assert (await _login(guest, _totp(TOTP_SECRET, clock))).status_code == 200, "authenticator lama tetap"


@pytest.mark.parametrize("requested_hours_ago", [None, 23, 72])
async def test_replacing_an_authenticator_needs_a_matured_reset(
    guest, clock, pg_url, requested_hours_ago: int | None
) -> None:
    """finance-api tidak hanya percaya bot: tanpa permintaan ganti 24 sampai 72 jam lalu, pemasangan ditolak."""
    from whatsapp_platform.shared.utils.hashing import sha256_hex

    if requested_hours_ago is not None:
        requested = clock.now - timedelta(hours=requested_hours_ago)
        await run_sql(pg_url, f"UPDATE finance_api_authenticator SET reset_requested_at = '{requested.isoformat()}'")  # noqa: S608
    await _extra_offer(pg_url, sha256_hex("token-palsu"), secret="GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ")

    response = await _enroll(guest, "token-palsu", _totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", clock))

    assert response.status_code == 401
    assert _error(response) == "enrollment_expired"


# ── Ganti authenticator dari terminal server ─────────────────────────────────


async def test_manage_command_skips_the_24_hour_wait(guest, bot, clock, api_db_url, monkeypatch, capsys) -> None:
    """Pemilik yang memegang terminal server tidak perlu menunggu; lewat WhatsApp saja tetap 24 jam."""
    from whatsapp_platform.finance_api import manage

    manage_env(monkeypatch, api_db_url)
    assert (await bot.request_code(OWNER)).outcome is PairingOutcome.ALREADY_ENROLLED

    assert await manage.approve_authenticator_reset(clock=clock) == 0
    assert "kirim !cashflow" in capsys.readouterr().out

    offer = await _offer(guest, bot)
    assert (await _login(guest, _totp(TOTP_SECRET, clock))).status_code == 200, "authenticator lama tetap"
    clock.advance(seconds=30)
    enrolled = await _enroll(guest, offer["enrollment_token"], _totp(offer["secret"], clock))
    assert enrolled.status_code == 200, enrolled.text


async def test_manage_reset_can_still_be_cancelled_from_whatsapp(bot, clock, api_db_url, monkeypatch) -> None:
    from whatsapp_platform.finance_api import manage

    manage_env(monkeypatch, api_db_url)
    assert await manage.approve_authenticator_reset(clock=clock) == 0

    assert (await bot.cancel_reset(OWNER)).outcome is PairingOutcome.RESET_CANCELLED
    assert (await bot.request_code(OWNER)).outcome is PairingOutcome.ALREADY_ENROLLED


@pytest.mark.usefixtures("unenrolled")
async def test_manage_command_without_an_authenticator(clock, api_db_url, monkeypatch, capsys) -> None:
    from whatsapp_platform.finance_api import manage

    manage_env(monkeypatch, api_db_url)
    assert await manage.approve_authenticator_reset(clock=clock) == 0
    assert "Belum ada authenticator" in capsys.readouterr().out
