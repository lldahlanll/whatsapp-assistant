"""Klien HTTP untuk API tugas Hermes Agent (`/v1/runs`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

_TIMEOUT = httpx.Timeout(15.0, connect=3.0)
# Panggilan pertama setelah Hermes menyala memuat semua plugin dan bisa makan beberapa detik.
_TOOLSETS_TIMEOUT = httpx.Timeout(30.0, connect=3.0)


class HermesError(Exception):
    """Permintaan ditolak Hermes; mengulang tidak akan membantu."""


class HermesUnavailableError(HermesError):
    """Hermes mati, belum siap, atau tidak menjawab; layak dicoba lagi."""


class HermesBusyError(HermesError):
    """Hermes masih mengerjakan tugas lain."""


class HermesRunLostError(HermesError):
    """Hermes tidak mengenal run ini."""


@dataclass(frozen=True)
class HermesRun:
    status: str
    output: str = ""
    error: str = ""


class HermesClient:
    def __init__(self, client: httpx.AsyncClient, base_url: str, api_key: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"}

    async def enabled_toolsets(self) -> set[str]:
        data = await self._request("GET", "/v1/toolsets", timeout=_TOOLSETS_TIMEOUT)
        items = data.get("data")
        if not isinstance(items, list):
            raise HermesError("Unexpected /v1/toolsets response")
        return {str(item.get("name")) for item in items if item.get("enabled")}

    async def instance_id(self) -> str | None:
        """Penanda proses Hermes; berubah tiap kali Hermes di-restart. None jika tidak diketahui."""
        data = await self._request("GET", "/health/detailed")
        platforms = data.get("platforms")
        api = platforms.get("api_server") if isinstance(platforms, dict) else None
        if not isinstance(api, dict) or not api.get("writer_start_time"):
            return None
        return f"{api.get('writer_pid')}:{api['writer_start_time']}"

    async def start_run(self, key: str, question: str, instructions: str) -> str:
        """Mulai riset. ``key`` yang sama dengan isi yang sama mengembalikan run yang sama, bukan run baru."""
        data = await self._request(
            "POST",
            "/v1/runs",
            json={"input": question, "instructions": instructions},
            headers={"Idempotency-Key": key},
        )
        run_id = data.get("run_id")
        if not run_id:
            raise HermesError("Hermes returned no run_id")
        return str(run_id)

    async def get_run(self, run_id: str) -> HermesRun:
        data = await self._request("GET", f"/v1/runs/{run_id}")
        return HermesRun(
            status=str(data.get("status") or ""),
            output=str(data.get("output") or ""),
            error=str(data.get("error") or ""),
        )

    async def stop_run(self, run_id: str) -> None:
        await self._request("POST", f"/v1/runs/{run_id}/stop")

    async def _request(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout = _TIMEOUT,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(
                method, self._base_url + path, json=json, headers={**self._headers, **(headers or {})}, timeout=timeout
            )
        except httpx.TransportError as exc:
            raise HermesUnavailableError(f"{type(exc).__name__}: {exc}") from exc
        if response.status_code == 429:
            raise HermesBusyError("Hermes is at its run limit")
        if response.status_code == 404:
            raise HermesRunLostError(f"{method} {path}: 404")
        if response.status_code >= 500:
            raise HermesUnavailableError(f"{method} {path}: {response.status_code}")
        if response.status_code >= 400:
            raise HermesError(f"{method} {path}: {response.status_code} {response.text[:200]}")
        try:
            data = response.json()
        except ValueError as exc:
            raise HermesError(f"{method} {path}: invalid JSON") from exc
        if not isinstance(data, dict):
            raise HermesError(f"{method} {path}: unexpected JSON")
        return data
