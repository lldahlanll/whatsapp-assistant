"""Klien Hermes terhadap jawaban HTTP tiruan (bentuknya diambil dari Hermes v0.21.5)."""

import json

import httpx
import pytest

from whatsapp_platform.infrastructure.agent.hermes_client import (
    HermesBusyError,
    HermesClient,
    HermesError,
    HermesRunLostError,
    HermesUnavailableError,
)


def _client(handler) -> HermesClient:
    return HermesClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "http://hermes:8642/", "rahasia")


async def test_start_run_sends_key_and_auth() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"run_id": "run_1", "status": "started", "replayed": False})

    assert await _client(handler).start_run("job-1", "tanya", "aturan") == "run_1"
    request = seen[0]
    assert str(request.url) == "http://hermes:8642/v1/runs"
    assert request.headers["Authorization"] == "Bearer rahasia"
    assert request.headers["Idempotency-Key"] == "job-1"
    assert json.loads(request.content) == {"input": "tanya", "instructions": "aturan"}


async def test_get_run_and_toolsets() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/toolsets":
            return httpx.Response(200, json={"data": [{"name": "web", "enabled": True}, {"name": "file"}]})
        return httpx.Response(200, json={"run_id": "run_1", "status": "completed", "output": "Halo"})

    client = _client(handler)
    assert await client.enabled_toolsets() == {"web"}
    run = await client.get_run("run_1")
    assert (run.status, run.output) == ("completed", "Halo")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"platforms": {"api_server": {"writer_pid": 150, "writer_start_time": 99}}}, "150:99"),
        ({"platforms": {"api_server": {"writer_pid": 150}}}, None),
        ({"platforms": None}, None),
        ({}, None),
    ],
)
async def test_instance_id(body: dict, expected: str | None) -> None:
    assert await _client(lambda _: httpx.Response(200, json=body)).instance_id() == expected


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, HermesBusyError), (404, HermesRunLostError), (503, HermesUnavailableError), (401, HermesError)],
)
async def test_http_errors(status: int, error: type[Exception]) -> None:
    with pytest.raises(HermesError) as caught:
        await _client(lambda _: httpx.Response(status, json={})).get_run("run_1")
    assert type(caught.value) is error


async def test_connection_failure_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("mati", request=request)

    with pytest.raises(HermesUnavailableError):
        await _client(handler).stop_run("run_1")


@pytest.mark.parametrize("body", [b"bukan json", b"[]"])
async def test_unexpected_body_is_rejected(body: bytes) -> None:
    with pytest.raises(HermesError):
        await _client(lambda _: httpx.Response(200, content=body)).get_run("run_1")
