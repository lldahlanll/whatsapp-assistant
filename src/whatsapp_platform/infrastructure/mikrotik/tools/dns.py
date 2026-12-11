"""DNS configuration and status tool."""

from __future__ import annotations

import re
from typing import Any

from whatsapp_platform.infrastructure.mikrotik.client import MikroTikRestClient

_SIZE_UNITS_KIB = {"": 1, "kib": 1, "kb": 1, "mib": 1024, "mb": 1024, "gib": 1024 * 1024, "gb": 1024 * 1024}
_SIZE_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*$")


def _to_kib(value: Any) -> int:
    """Parse a RouterOS size value ("2048", "2048KiB", "2MiB") into KiB."""
    if isinstance(value, int | float):
        return int(value)
    match = _SIZE_PATTERN.match(str(value or "0"))
    if not match:
        return 0
    number, unit = match.groups()
    return int(float(number) * _SIZE_UNITS_KIB.get(unit.lower(), 1))


async def get_dns_status(client: MikroTikRestClient) -> dict[str, Any]:
    """Retrieve DNS settings and cache metrics.

    Queries: `/ip/dns`
    """
    raw_dns = await client.get("ip/dns")
    dns: dict[str, Any] = (
        raw_dns[0] if isinstance(raw_dns, list) and raw_dns else (
            raw_dns if isinstance(raw_dns, dict) else {}
        )
    )

    servers = dns.get("servers", "")
    dynamic_servers = dns.get("dynamic-servers", "")
    allow_remote = (
        dns.get("allow-remote-requests") == "true" or dns.get("allow-remote-requests") is True
    )

    return {
        "servers": servers.split(",") if servers else [],
        "dynamic_servers": dynamic_servers.split(",") if dynamic_servers else [],
        "allow_remote_requests": allow_remote,
        "cache_size_kb": _to_kib(dns.get("cache-size", 0)),
        "cache_used_kb": _to_kib(dns.get("cache-used", 0)),
        "doh_server": dns.get("use-doh-server", ""),
        "doh_max_concurrent_queries": dns.get("doh-max-concurrent-queries"),
    }
