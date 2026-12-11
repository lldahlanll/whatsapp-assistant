"""Interface statistics and traffic monitoring tools."""

from __future__ import annotations

import re
import time
from typing import Any

from whatsapp_platform.infrastructure.mikrotik.client import MikroTikRestClient


async def get_interfaces(client: MikroTikRestClient) -> list[dict[str, Any]]:
    """Retrieve structured interface status and summary metrics.

    Queries: `/interface`
    """
    raw_interfaces = await client.get("interface")
    items = raw_interfaces if isinstance(raw_interfaces, list) else [raw_interfaces]

    results: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue

        name = item.get("name", "unknown")
        if_type = item.get("type", "unknown")
        running = item.get("running") == "true" or item.get("running") is True
        disabled = item.get("disabled") == "true" or item.get("disabled") is True

        rx_byte = int(item.get("rx-byte", 0))
        tx_byte = int(item.get("tx-byte", 0))
        rx_packet = int(item.get("rx-packet", 0))
        tx_packet = int(item.get("tx-packet", 0))
        rx_error = int(item.get("rx-error", 0))
        tx_error = int(item.get("tx-error", 0))
        rx_drop = int(item.get("rx-drop", 0))
        tx_drop = int(item.get("tx-drop", 0))

        results.append({
            "name": name,
            "type": if_type,
            "running": running,
            "enabled": not disabled,
            "comment": item.get("comment", ""),
            "mac_address": item.get("mac-address"),
            "traffic": {
                "rx_bytes": rx_byte,
                "tx_bytes": tx_byte,
                "rx_packets": rx_packet,
                "tx_packets": tx_packet,
            },
            "health": {
                "rx_errors": rx_error,
                "tx_errors": tx_error,
                "rx_drops": rx_drop,
                "tx_drops": tx_drop,
            },
        })

    return results


_TUNNEL_WAN_TYPES = ("pppoe-out", "lte", "l2tp-out", "sstp-out", "ovpn-out", "pptp-out")
_WAN_NAME_PATTERN = re.compile(r"wan|internet|isp")
_ETHER1_PATTERN = re.compile(r"^ether1(?![0-9])")


def select_wan_interfaces(interfaces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the interfaces that most likely carry the internet uplink.

    Candidates are ranked in tiers and only the best tier present is returned, so an
    uplink that rides on another port (pppoe-out1 over ether1) is judged by the
    uplink itself rather than by the physical port underneath it:

    1. dial-out / cellular uplinks (pppoe-out, lte, ...)
    2. interfaces named like an uplink (``wan``, ``internet``, ``isp``)
    3. ``ether1`` itself (RouterOS default WAN port), never ``ether10``-``ether19``

    Disabled interfaces are ignored; running state is NOT a filter, so a WAN that
    is down is still returned (and can be reported as down).
    """
    enabled = [i for i in interfaces if i.get("enabled", True)]
    tiers = (
        [i for i in enabled if i.get("type") in _TUNNEL_WAN_TYPES],
        [i for i in enabled if _WAN_NAME_PATTERN.search(str(i.get("name", "")).lower())],
        [i for i in enabled if _ETHER1_PATTERN.match(str(i.get("name", "")).lower())],
    )
    for tier in tiers:
        if tier:
            return tier
    return []


async def get_interface_traffic(
    client: MikroTikRestClient,
    interface_name: str | None = None,
) -> dict[str, Any]:
    """Retrieve cumulative traffic counters (bytes since boot/reset) for interfaces.

    If interface_name is None, returns the detected WAN uplink(s); when no uplink can be
    identified, returns the running interfaces.
    """
    interfaces = await get_interfaces(client)

    if interface_name:
        wanted = interface_name.lower()
        target_interfaces = [iface for iface in interfaces if iface["name"].lower() == wanted]
        if not target_interfaces:
            target_interfaces = [iface for iface in interfaces if wanted in iface["name"].lower()]
    else:
        target_interfaces = select_wan_interfaces(interfaces)[:3] or [
            iface for iface in interfaces if iface["running"]
        ]

    return {
        "timestamp": time.time(),
        "requested_interface": interface_name,
        "interfaces": target_interfaces,
        "total_interfaces": len(interfaces),
    }
