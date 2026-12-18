"""Siapa pun di internet bisa memanggil API ini: yang salah ditolak rapi, dan tidak ada yang bocor."""

import base64
from decimal import Decimal

import pytest
from sqlalchemy.engine import make_url
from structlog.testing import capture_logs

from tests.pg import run_sql
from tests.test_finance_api.conftest import OTHER, OWNER, FlakyDatabase

PATHS = ("/v1/summary", "/v1/transactions", "/v1/filters", "/v1/guides/budget")


@pytest.mark.parametrize("path", PATHS)
async def test_every_endpoint_needs_the_token(client, path: str) -> None:
    auth = {"Authorization": client.headers.pop("Authorization")}
    token = auth["Authorization"].removeprefix("Bearer ")
    answers = []
    for header in (
        None, "", "Bearer", "Bearer ", "Bearer salah", f"Basic {token}", token, f"Bearer {token}x",
        "Bearer é".encode("latin-1"),
    ):
        response = await client.get(path, headers={} if header is None else {"Authorization": header})
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        answers.append(response.json())
    assert answers[0]["error"]["code"] == "unauthorized"
    assert all(answer == answers[0] for answer in answers)
    assert (await client.get(path, headers=auth)).status_code == 200
    assert (await client.get(path, params={"token": token, "Authorization": token})).status_code == 401


async def test_token_is_checked_before_parameters(client) -> None:
    del client.headers["Authorization"]
    assert (await client.get("/v1/summary", params={"month": "ngawur"})).status_code == 401


def _cursor(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


@pytest.mark.parametrize(
    ("path", "name", "value"),
    [
        *(
            ("/v1/summary", "month", v)
            for v in ("", "2026-13", "2026-00", "2026-1", "1999-12", "2026-12\n", "２０２６-12")
        ),
        ("/v1/transactions", "month", "2026-12-01"),
        ("/v1/transactions", "type", "hutang"),
        *(("/v1/transactions", "limit", v) for v in ("0", "-1", "101", "x", "9" * 40)),
        ("/v1/transactions", "q", "a" * 101),
        ("/v1/transactions", "account_id", "a" * 37),
        *(
            ("/v1/transactions", "cursor", v)
            for v in (
                "", "bukan-base64!", "é", _cursor("tanpa pemisah"), _cursor("bukan tanggal|id"),
                _cursor("2026-12-14|id"),
                _cursor("0001-01-01T00:00:00+14:00|id"), _cursor("2026-12-14T00:00:00+00:00|"), "a" * 5000,
            )
        ),
    ],
)
async def test_bad_parameters_are_named(client, path: str, name: str, value: str) -> None:
    response = await client.get(path, params={name: value})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_parameter"
    assert f"'{name}'" in error["message"]


@pytest.mark.parametrize("query", ["q=a%00b", "account_id=%00", "q=%25_%5C'%22;--", "q=%20%20", "q=%ED%A0%BD"])
async def test_odd_text_is_not_an_error(client, query: str) -> None:
    assert (await client.get(f"/v1/transactions?{query}")).status_code == 200


async def test_unknown_paths_and_methods(client) -> None:
    for path in ("/", "/docs", "/redoc", "/openapi.json", "/v1", "/v1/summary/", "/v2/summary"):
        response = await client.get(path)
        assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found"), path
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        response = await client.request(method, "/v1/transactions")
        assert (response.status_code, response.json()["error"]["code"]) == (405, "method_not_allowed")


async def test_every_answer_forbids_caching(client) -> None:
    for path in (*PATHS, "/health", "/tidak-ada", "/v1/summary?month=x"):
        assert (await client.get(path)).headers["Cache-Control"] == "no-store"
    del client.headers["Authorization"]
    response = await client.get("/v1/summary", headers={"Origin": "https://jahat.example"})
    assert response.headers["Cache-Control"] == "no-store"
    assert "access-control-allow-origin" not in response.headers


async def test_other_owners_are_never_shown(client, svc) -> None:
    other = (await svc.create_account(OTHER, "Rahasia", initial_balance=Decimal("777"))).id
    tx = await svc.add_expense(OTHER, Decimal("7"), "rahasia", "Transport", other)
    await svc.set_budget(OTHER, "Transport", Decimal("70"))
    await svc.create_account(OWNER, "Dompet")

    for path in (
        *PATHS, f"/v1/transactions?account_id={other}", f"/v1/transactions?category_id={tx.category_id}",
        f"/v1/transactions?q={tx.human_tx_id}",
    ):
        text = (await client.get(path)).text
        assert all(secret not in text.lower() for secret in ("rahasia", "777", other, tx.human_tx_id.lower())), path


async def test_failed_query_leaks_nothing(client, pg_url: str, capfd) -> None:
    await run_sql(pg_url, "REVOKE SELECT ON finance_transactions FROM finance_reader")

    with capture_logs() as logs:
        response = await client.get("/v1/transactions", params={"q": "katakunci-rahasia"})
        await client.get("/katakunci-rahasia")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert any(entry.get("error_type") == "ProgrammingError" for entry in logs)
    captured = capfd.readouterr()
    written = str(logs) + captured.out + captured.err + response.text
    assert "katakunci-rahasia" not in written
    assert client.headers["Authorization"].removeprefix("Bearer ") not in written
    assert "finance_reader" not in response.text


async def test_requests_are_logged_without_contents(client) -> None:
    with capture_logs() as logs:
        await client.get("/v1/transactions", params={"q": "katakunci-rahasia"})
        await client.get("/health")
    [entry] = logs  # /health yang sehat tidak dicatat, karena dipanggil terus-menerus
    assert (entry["path"], entry["status"], entry["method"]) == ("/v1/transactions", 200, "GET")
    assert "katakunci-rahasia" not in str(entry)


async def test_health_needs_no_token(client) -> None:
    del client.headers["Authorization"]
    response = await client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


async def test_recovers_after_database_outage(make_client, api_db_url: str) -> None:
    url = make_url(api_db_url)
    database = FlakyDatabase(url.host, url.port)
    await database.up()
    client = await make_client(url.set(host="127.0.0.1", port=database.port).render_as_string(hide_password=False))
    assert (await client.get("/v1/summary")).status_code == 200

    await database.down()
    for path in (*PATHS, "/health"):
        response = await client.get(path)
        assert response.status_code == 503, path
        assert response.json()["error"]["code"] == "database_unavailable"

    await database.up()
    for path in (*PATHS, "/health"):
        assert (await client.get(path)).status_code == 200, path
    await database.down()


async def test_starts_while_database_is_down(make_client, api_db_url: str) -> None:
    dead = make_url(api_db_url).set(host="127.0.0.1", port=1).render_as_string(hide_password=False)
    client = await make_client(dead, login=False)
    assert (await client.get("/v1/summary", headers={"Authorization": "Bearer apa-saja"})).status_code == 503
    login = await client.post("/v1/auth/login", json={"phone": "081234567890", "code": "123456"})
    assert login.status_code == 503
