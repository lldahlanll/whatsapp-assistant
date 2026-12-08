"""Regression tests for logic / business-logic bugs found in the MikroTik monitoring audit."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.bot_command import BotCommand
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.domain.value_objects.message_status import MessageStatus
from whatsapp_platform.features.commands.context import CommandContext
from whatsapp_platform.features.commands.handlers.network import NetworkCommandHandler
from whatsapp_platform.features.network.formatter import (
    format_dhcp_report,
    format_health_report,
    format_security_report,
    format_traffic_report,
)
from whatsapp_platform.features.network.rate_guard import NetworkRateGuard
from whatsapp_platform.infrastructure.ai.compact_formatter import compact_tool_result
from whatsapp_platform.infrastructure.mikrotik.cache import MikroTikCache
from whatsapp_platform.infrastructure.mikrotik.tool_executor import MikroTikToolExecutor
from whatsapp_platform.infrastructure.mikrotik.tool_schema import MIKROTIK_TOOLS
from whatsapp_platform.infrastructure.mikrotik.toolbox import NetworkToolbox
from whatsapp_platform.infrastructure.mikrotik.tools.dhcp import get_dhcp_leases
from whatsapp_platform.infrastructure.mikrotik.tools.dns import get_dns_status
from whatsapp_platform.infrastructure.mikrotik.tools.firewall import get_firewall_rules
from whatsapp_platform.infrastructure.mikrotik.tools.health_score import calculate_health_score
from whatsapp_platform.infrastructure.mikrotik.tools.interfaces import get_interface_traffic
from whatsapp_platform.infrastructure.mikrotik.tools.security import security_audit

USER = JID.parse("628123456789@s.whatsapp.net")


class FakeRouter:
    """Minimal stand-in for MikroTikRestClient returning canned REST payloads."""

    is_enabled = True

    def __init__(self, data: dict[str, Any], fail: set[str] | None = None) -> None:
        self._data = data
        self._fail = fail or set()

    async def get(self, endpoint: str, params: dict[str, Any] | None = None) -> Any:
        if endpoint in self._fail:
            raise RuntimeError(f"endpoint {endpoint} unavailable")
        return self._data.get(endpoint, [])


def _iface(
    name: str,
    running: bool,
    if_type: str = "ether",
    packets: int = 0,
    errors: int = 0,
    drops: int = 0,
) -> dict[str, Any]:
    return {
        "name": name,
        "type": if_type,
        "running": running,
        "enabled": True,
        "traffic": {"rx_bytes": 0, "tx_bytes": 0, "rx_packets": packets, "tx_packets": 0},
        "health": {"rx_errors": errors, "tx_errors": 0, "rx_drops": drops, "tx_drops": 0},
    }


_SYSTEM = {"cpu_load": 5, "memory": {"usage_pct": 30}, "hdd": {"usage_pct": 40}}
_FIREWALL = [
    {"chain": "input", "action": "drop", "connection_state": "invalid", "disabled": False},
    {"chain": "input", "action": "drop", "disabled": False},
]
_DNS = {"servers": ["1.1.1.1"], "dynamic_servers": [], "allow_remote_requests": False}


def _metrics(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "system": _SYSTEM,
        "interfaces": [_iface("ether1-WAN", True)],
        "firewall": _FIREWALL,
        "dns": _DNS,
        "dhcp": [],
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Health score
# ---------------------------------------------------------------------------


def test_health_wan_down_with_lan_up_is_critical() -> None:
    result = calculate_health_score(
        _metrics(interfaces=[_iface("ether1-WAN", False), _iface("ether2-LAN", True)])
    )
    assert result["status"] == "CRITICAL"
    assert "DOWN" in result["details"]["wan"]
    assert any("WAN" in issue for issue in result["issues"])


def test_health_ether10_is_not_mistaken_for_wan() -> None:
    result = calculate_health_score(
        _metrics(interfaces=[_iface("pppoe-out1", False, "pppoe-out"), _iface("ether10", True)])
    )
    assert result["status"] == "CRITICAL"
    assert "pppoe-out1" in result["details"]["wan"]


def test_health_pppoe_down_is_not_masked_by_its_running_ether1() -> None:
    result = calculate_health_score(
        _metrics(interfaces=[_iface("ether1", True), _iface("pppoe-out1", False, "pppoe-out")])
    )
    assert result["status"] == "CRITICAL"


def test_health_without_any_firewall_rule_is_not_healthy() -> None:
    result = calculate_health_score(_metrics(firewall=[]))
    assert result["status"] not in ("HEALTHY", "GOOD")
    assert any("firewall" in issue.lower() for issue in result["issues"])


def test_health_interface_errors_judged_relative_to_traffic() -> None:
    busy = _iface("ether1-WAN", True, packets=1_000_000_000, errors=12, drops=5000)
    result = calculate_health_score(_metrics(interfaces=[busy]))
    assert result["category_scores"]["interface"] == 15.0


def test_health_interface_high_error_ratio_still_flagged() -> None:
    bad = _iface("ether1-WAN", True, packets=10_000, errors=500, drops=0)
    result = calculate_health_score(_metrics(interfaces=[bad]))
    assert result["category_scores"]["interface"] == 4.0


def test_health_invalid_drop_detected_by_connection_state_not_comment() -> None:
    real = [{"chain": "input", "action": "drop", "connection_state": "invalid", "disabled": False}]
    comment_only = [{"chain": "input", "action": "drop", "comment": "invalid", "disabled": False}]
    assert calculate_health_score(_metrics(firewall=real))["category_scores"]["firewall"] == 15.0
    assert calculate_health_score(_metrics(firewall=comment_only))["category_scores"]["firewall"] == 12.0


@pytest.mark.asyncio
async def test_firewall_rules_expose_connection_state() -> None:
    router = FakeRouter({"ip/firewall/filter": [
        {"chain": "input", "action": "drop", "connection-state": "invalid"},
    ]})
    rules = await get_firewall_rules(router)  # type: ignore[arg-type]
    assert rules[0]["connection_state"] == "invalid"


# ---------------------------------------------------------------------------
# Traffic
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_traffic_autodetect_prefers_real_wan_over_lan_ports() -> None:
    router = FakeRouter({"interface": [
        {"name": n, "type": t, "running": "true"}
        for n, t in [("ether2", "ether"), ("ether3", "ether"), ("ether4", "ether"), ("pppoe-out1", "pppoe-out")]
    ]})
    report = await get_interface_traffic(router)  # type: ignore[arg-type]
    assert [i["name"] for i in report["interfaces"]] == ["pppoe-out1"]


@pytest.mark.asyncio
async def test_traffic_unknown_interface_says_not_found() -> None:
    router = FakeRouter({"interface": [{"name": "ether1", "type": "ether", "running": "true"}]})
    report = await get_interface_traffic(router, interface_name="wlan9")  # type: ignore[arg-type]
    assert report["interfaces"] == []
    assert "tidak ditemukan" in format_traffic_report(report).lower()


def test_traffic_tool_schema_does_not_promise_live_bps() -> None:
    traffic = next(t for t in MIKROTIK_TOOLS if t.name == "mikrotik_get_traffic")
    assert "bps" not in traffic.description
    assert "kumulatif" in traffic.description.lower()


def test_logs_tool_schema_limit_matches_executor_cap() -> None:
    logs = next(t for t in MIKROTIK_TOOLS if t.name == "mikrotik_get_logs")
    limit_param = next(p for p in logs.parameters if p.name == "limit")
    assert "maksimal 20" in limit_param.description


# ---------------------------------------------------------------------------
# Security audit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_security_audit_failed_checks_do_not_report_clean() -> None:
    router = FakeRouter({}, fail={"ip/service", "ip/dns", "ip/firewall/filter", "user"})
    report = await security_audit(router)  # type: ignore[arg-type]
    assert report["complete"] is False
    assert report["highest_severity"] != "CLEAN"
    assert set(report["incomplete_checks"]) == {"services", "dns", "firewall", "users"}
    text = format_security_report(report)
    assert "kondisi aman" not in text.lower()
    assert "tidak lengkap" in text.lower()


@pytest.mark.asyncio
async def test_security_audit_complete_when_all_checks_succeed() -> None:
    router = FakeRouter({"ip/firewall/filter": _raw_good_firewall()})
    report = await security_audit(router)  # type: ignore[arg-type]
    assert report["complete"] is True
    assert report["incomplete_checks"] == []


def _raw_good_firewall() -> list[dict[str, Any]]:
    return [
        {"chain": "input", "action": "drop", "connection-state": "invalid"},
        {"chain": "input", "action": "drop", "in-interface-list": "!LAN"},
    ]


@pytest.mark.asyncio
async def test_security_audit_drop_invalid_alone_is_not_a_default_drop() -> None:
    router = FakeRouter({"ip/firewall/filter": [
        {"chain": "input", "action": "drop", "connection-state": "invalid", "comment": "drop invalid"},
    ]})
    report = await security_audit(router)  # type: ignore[arg-type]
    assert any(f["title"] == "Missing default drop rule on input chain" for f in report["findings"])


@pytest.mark.asyncio
async def test_security_audit_invalid_drop_recognised_without_comment() -> None:
    router = FakeRouter({"ip/firewall/filter": _raw_good_firewall()})
    report = await security_audit(router)  # type: ignore[arg-type]
    titles = [f["title"] for f in report["findings"]]
    assert "Invalid connection drop rule missing" not in titles
    assert "Missing default drop rule on input chain" not in titles


@pytest.mark.asyncio
async def test_security_audit_flags_unrestricted_api_ssl() -> None:
    router = FakeRouter({
        "ip/service": [{"name": "api-ssl", "port": "8729", "disabled": "false", "address": ""}],
        "ip/firewall/filter": _raw_good_firewall(),
    })
    report = await security_audit(router)  # type: ignore[arg-type]
    assert any("api-ssl" in f["title"] for f in report["findings"])


# ---------------------------------------------------------------------------
# DNS / DHCP
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(("raw", "expected"), [("2048KiB", 2048), ("2MiB", 2048), ("2048", 2048)])
async def test_dns_cache_size_accepts_unit_suffix(raw: str, expected: int) -> None:
    router = FakeRouter({"ip/dns": {"servers": "1.1.1.1", "cache-size": raw, "cache-used": "30KiB"}})
    dns = await get_dns_status(router)  # type: ignore[arg-type]
    assert dns["cache_size_kb"] == expected
    assert dns["cache_used_kb"] == 30


@pytest.mark.asyncio
async def test_dhcp_report_separates_offline_leases() -> None:
    router = FakeRouter({"ip/dhcp-server/lease": [
        {"address": "10.0.0.2", "host-name": "printer", "status": "waiting"},
        {"address": "10.0.0.3", "host-name": "laptop", "status": "bound", "mac-address": "AA:BB:CC:00:11:22"},
    ]})
    leases = await get_dhcp_leases(router)  # type: ignore[arg-type]
    text = format_dhcp_report(leases)
    assert "1 perangkat terhubung" in text
    printer_line = next(line for line in text.splitlines() if "printer" in line)
    assert "offline" in printer_line.lower()
    assert "AA:BB:CC:00:11:22" in text


@pytest.mark.asyncio
async def test_health_report_counts_only_bound_dhcp_clients() -> None:
    router = FakeRouter({
        "system/resource": {"cpu-load": "4", "total-memory": "100", "free-memory": "50"},
        "interface": [{"name": "ether1-WAN", "type": "ether", "running": "true"}],
        "ip/dns": {"servers": "1.1.1.1"},
        "ip/dhcp-server/lease": [
            {"address": "10.0.0.2", "status": "waiting"},
            {"address": "10.0.0.3", "status": "bound"},
        ],
    })
    toolbox = NetworkToolbox(
        router,  # type: ignore[arg-type]
        MikroTikCache(),
        SimpleNamespace(mikrotik_host="r", network_cache_ttl_system=0),  # type: ignore[arg-type]
    )
    report = await toolbox.get_health_report()
    assert report["active_dhcp_count"] == 1


# ---------------------------------------------------------------------------
# Health formatter
# ---------------------------------------------------------------------------


def test_health_formatter_shows_issues_and_no_all_clear_when_critical() -> None:
    report = {
        "system": {"memory": {}},
        "health_score": {"score": 87, "status": "CRITICAL", "issues": ["WAN DOWN (ether1-WAN)"]},
    }
    text = format_health_report(report)
    assert "WAN DOWN (ether1-WAN)" in text
    assert "Tidak ditemukan masalah kritis" not in text


def test_health_formatter_missing_status_is_not_healthy() -> None:
    text = format_health_report({"system": {"memory": {}}, "health_score": {}})
    assert "HEALTHY" not in text


# ---------------------------------------------------------------------------
# AI tool executor
# ---------------------------------------------------------------------------


def _executor(toolbox: Any, rate_guard: NetworkRateGuard | None = None) -> MikroTikToolExecutor:
    perm = MagicMock()
    perm.has_network_read_permission.return_value = True
    toolbox.is_enabled = True
    return MikroTikToolExecutor(toolbox, perm, rate_guard=rate_guard)


@pytest.mark.asyncio
async def test_executor_dhcp_keeps_mac_and_hostname() -> None:
    router = FakeRouter({"ip/dhcp-server/lease": [
        {"address": "192.168.88.10", "mac-address": "AA:BB:CC:DD:EE:FF", "host-name": "iPhone-Budi", "status": "bound"},
    ]})
    toolbox = MagicMock()
    toolbox.get_dhcp_report = AsyncMock(return_value=await get_dhcp_leases(router))  # type: ignore[arg-type]
    res = json.loads(await _executor(toolbox).execute("mikrotik_get_dhcp_leases", {}, USER, USER))
    device = res["data"]["devices"][0]
    assert device["mac"] == "AA:BB:CC:DD:EE:FF"
    assert device["hostname"] == "iPhone-Budi"


@pytest.mark.asyncio
async def test_executor_firewall_keeps_nat_target() -> None:
    toolbox = MagicMock()
    toolbox.get_firewall_report = AsyncMock(return_value={
        "filter_rules": [],
        "nat_rules": [{"chain": "dstnat", "action": "dst-nat", "to_addresses": "192.168.88.5", "to_ports": "80"}],
    })
    res = json.loads(await _executor(toolbox).execute("mikrotik_get_firewall", {}, USER, USER))
    nat = res["data"]["sample_nat_rules"][0]
    assert nat["to_addresses"] == "192.168.88.5"
    assert nat["to_ports"] == "80"


@pytest.mark.asyncio
async def test_executor_applies_network_rate_limit() -> None:
    toolbox = MagicMock()
    toolbox.get_security_report = AsyncMock(return_value={"security_score": 100})
    executor = _executor(toolbox, rate_guard=NetworkRateGuard())
    results = [
        json.loads(await executor.execute("mikrotik_audit_security", {}, USER, USER))["status"]
        for _ in range(6)
    ]
    assert results[:5] == ["success"] * 5
    assert results[5] == "error"
    assert toolbox.get_security_report.await_count == 5


# ---------------------------------------------------------------------------
# !network command handler rate limiting
# ---------------------------------------------------------------------------


def _ctx(text: str) -> CommandContext:
    msg = Message(
        id="m1",
        chat_jid=USER,
        sender_jid=USER,
        content=TextContent(text=text),
        direction=MessageDirection.INBOUND,
        status=MessageStatus.DELIVERED,
        timestamp=datetime.now(UTC),
    )
    send_uc = AsyncMock()
    send_uc.execute = AsyncMock(return_value=msg)
    return CommandContext(command=BotCommand.parse(text, prefix="!"), message=msg, send_message_uc=send_uc)


def _handler(rate_guard: Any) -> tuple[NetworkCommandHandler, MagicMock]:
    toolbox = MagicMock()
    toolbox.is_enabled = True
    toolbox.get_security_report = AsyncMock(return_value={"findings": [], "complete": True})
    perm = MagicMock()
    perm.has_network_read_permission.return_value = True
    return NetworkCommandHandler(toolbox, perm, rate_guard), toolbox


@pytest.mark.asyncio
async def test_command_aliases_share_one_rate_limit_bucket() -> None:
    handler, toolbox = _handler(NetworkRateGuard())
    for _ in range(5):
        await handler.handle(_ctx("!network security"))
    ctx = _ctx("!network audit")
    await handler.handle(ctx)
    assert "rate limit" in ctx.send_message_uc.execute.call_args[0][1].lower()
    assert toolbox.get_security_report.await_count == 5


@pytest.mark.asyncio
async def test_unknown_subcommand_does_not_consume_rate_limit() -> None:
    guard = MagicMock()
    guard.check_and_record = AsyncMock(return_value=True)
    handler, _ = _handler(guard)
    ctx = _ctx("!network bogus")
    await handler.handle(ctx)
    guard.check_and_record.assert_not_awaited()
    assert "tidak dikenali" in ctx.send_message_uc.execute.call_args[0][1]


# ---------------------------------------------------------------------------
# AI tool-result compaction
# ---------------------------------------------------------------------------


def _realistic_health_report() -> dict[str, Any]:
    return {
        "system": {
            "version": "7.15.2 (stable)", "board_name": "C53UiG+5HPaxD2HPaxD", "platform": "MikroTik",
            "uptime": "3w2d4h10m", "cpu_load": 4, "cpu_count": 4, "cpu_frequency": "864",
            "memory": {"total_bytes": 1073741824, "free_bytes": 800000000, "used_bytes": 273741824, "usage_pct": 25.5},
            "hdd": {"total_bytes": 134217728, "free_bytes": 100000000, "used_bytes": 34217728, "usage_pct": 25.5},
            "temperature": 48.0, "voltage": 24.1, "firmware": "7.15.2", "bad_blocks": "0",
        },
        "interfaces_count": 12, "running_interfaces": 6, "active_dhcp_count": 25, "firewall_rules_count": 30,
        "health_score": calculate_health_score(_metrics(
            interfaces=[_iface("ether1-WAN", False), _iface("ether2-LAN", True)]
        )),
        "timestamp": 1765180000.0,
    }


def test_compact_health_result_is_valid_json_with_score() -> None:
    raw = json.dumps({"status": "success", "data": _realistic_health_report()})
    out = json.loads(compact_tool_result("mikrotik_get_health", raw, max_chars=1000))
    assert out["data"]["health_score"]["status"] == "CRITICAL"
    assert out["data"]["health_score"]["issues"]


def test_compact_logs_keeps_newest_entries() -> None:
    logs = [
        {"time": f"10:{i:02d}", "topics": "system,info", "message": f"event number {i} " + "x" * 60}
        for i in range(15)
    ]
    raw = json.dumps({"status": "success", "data": logs})
    out = json.loads(compact_tool_result("mikrotik_get_logs", raw, max_chars=1000))
    assert out["data"]["logs"][0]["message"].startswith("event number 0 ")
    assert out["data"]["total_log_count"] == 15


def test_compact_dhcp_result_is_valid_json_with_totals() -> None:
    devices = [
        {"ip": f"192.168.88.{i}", "mac": f"AA:BB:CC:DD:EE:{i:02X}", "hostname": f"device-{i}", "status": "bound"}
        for i in range(35)
    ]
    raw = json.dumps({"status": "success", "data": {
        "total_devices_count": 40, "bound_devices_count": 35, "devices": devices, "has_more": True,
    }})
    out = json.loads(compact_tool_result("mikrotik_get_dhcp_leases", raw, max_chars=1000))
    assert out["data"]["total_devices_count"] == 40
    assert out["data"]["devices"]
