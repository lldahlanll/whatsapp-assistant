"""Network Health Score Calculator."""

from __future__ import annotations

from typing import Any

from whatsapp_platform.infrastructure.mikrotik.tools.interfaces import select_wan_interfaces

# Error/drop ratios (per packet) — interface counters are cumulative since boot, so they
# are judged relative to the traffic they carried instead of as absolute counts.
_ERR_RATIO_CLEAN = 0.0001  # 0.01%
_DROP_RATIO_CLEAN = 0.001  # 0.1%
_ERR_RATIO_MINOR = 0.001  # 0.1%
_DROP_RATIO_MINOR = 0.01  # 1%

_STATUS_LEVELS = (
    (90, "HEALTHY", "🟢"),
    (75, "GOOD", "🟡"),
    (60, "WARNING", "🟠"),
    (0, "CRITICAL", "🔴"),
)
_STATUS_RANK = {name: rank for rank, (_, name, _) in enumerate(_STATUS_LEVELS)}
_STATUS_EMOJI = {name: emoji for _, name, emoji in _STATUS_LEVELS}


def is_invalid_drop_rule(rule: dict[str, Any]) -> bool:
    """True for an active drop rule matching connection-state=invalid."""
    return rule.get("action") == "drop" and "invalid" in str(rule.get("connection_state") or "").lower()


def _status_for_score(score: int) -> str:
    for threshold, name, _ in _STATUS_LEVELS:
        if score >= threshold:
            return name
    return "CRITICAL"


def _worse(a: str, b: str) -> str:
    return a if _STATUS_RANK[a] >= _STATUS_RANK[b] else b


def calculate_health_score(metrics: dict[str, Any]) -> dict[str, Any]:
    """Calculate transparent 0-100 Network Health Score based on weighted metrics.

    Weights:
    - System Health (CPU): 20%
    - WAN Health (Link Status): 25%
    - Interface Health (Errors/Drops ratio): 15%
    - Firewall Status: 15%
    - DNS Status: 10%
    - DHCP Status: 5%
    - Resource Storage/RAM: 10%

    Some conditions override the weighted status regardless of score:
    - WAN uplink detected but down -> CRITICAL
    - No firewall filter rules at all -> at most WARNING
    """
    scores: dict[str, float] = {}
    details: dict[str, str] = {}
    issues: list[str] = []
    status_floor = "HEALTHY"  # best status still allowed after overrides

    system = metrics.get("system")
    interfaces = metrics.get("interfaces", [])
    firewall = metrics.get("firewall", [])
    dns = metrics.get("dns")
    dhcp = metrics.get("dhcp", [])

    # 1. System Health (20%)
    if system and isinstance(system, dict):
        cpu_load = system.get("cpu_load", 0)
        if cpu_load < 50:
            scores["system"] = 20.0
            details["system"] = f"CPU normal ({cpu_load}%)"
        elif cpu_load < 80:
            scores["system"] = 14.0
            details["system"] = f"CPU moderat ({cpu_load}%)"
        else:
            scores["system"] = 6.0
            details["system"] = f"CPU tinggi ({cpu_load}%)"
    else:
        scores["system"] = 0.0
        details["system"] = "UNKNOWN"

    # 2. WAN Health (25%)
    wan_ifaces = select_wan_interfaces(interfaces)
    if wan_ifaces:
        up = [i for i in wan_ifaces if i.get("running")]
        if up:
            scores["wan"] = 25.0
            details["wan"] = f"Link UP ({', '.join(i.get('name', '?') for i in up)})"
        else:
            names = ", ".join(i.get("name", "?") for i in wan_ifaces)
            scores["wan"] = 0.0
            details["wan"] = f"WAN DOWN ({names})"
            issues.append(f"WAN DOWN ({names}) — kemungkinan internet terputus")
            status_floor = _worse(status_floor, "CRITICAL")
    elif interfaces:
        running_count = sum(1 for iface in interfaces if iface.get("running"))
        if running_count > 0:
            scores["wan"] = 20.0
            details["wan"] = f"WAN tidak teridentifikasi ({running_count} interface aktif)"
        else:
            scores["wan"] = 5.0
            details["wan"] = "Tidak ada interface aktif"
    else:
        scores["wan"] = 0.0
        details["wan"] = "UNKNOWN"

    # 3. Interface Health (15%) - Errors and Drops relative to traffic
    active_ifaces = [i for i in interfaces if i.get("running") and i.get("enabled", True)]
    if interfaces:
        total_errors = sum(
            i.get("health", {}).get("rx_errors", 0) + i.get("health", {}).get("tx_errors", 0)
            for i in active_ifaces
        )
        total_drops = sum(
            i.get("health", {}).get("rx_drops", 0) + i.get("health", {}).get("tx_drops", 0)
            for i in active_ifaces
        )
        total_packets = sum(
            i.get("traffic", {}).get("rx_packets", 0) + i.get("traffic", {}).get("tx_packets", 0)
            for i in active_ifaces
        )
        if total_packets > 0:
            err_ratio = total_errors / total_packets
            drop_ratio = total_drops / total_packets
        else:
            # No traffic to compare against: any error at all is suspicious.
            err_ratio = 1.0 if total_errors else 0.0
            drop_ratio = 1.0 if total_drops else 0.0

        summary = f"{total_errors} err ({err_ratio:.4%}), {total_drops} drop ({drop_ratio:.3%})"
        if err_ratio < _ERR_RATIO_CLEAN and drop_ratio < _DROP_RATIO_CLEAN:
            scores["interface"] = 15.0
            details["interface"] = f"Bersih dari error/packet drop ({summary})"
        elif err_ratio < _ERR_RATIO_MINOR and drop_ratio < _DROP_RATIO_MINOR:
            scores["interface"] = 10.0
            details["interface"] = f"Minor error/drops ({summary})"
        else:
            scores["interface"] = 4.0
            details["interface"] = f"Banyak error/drop ({summary})"
            issues.append(f"Rasio error/drop interface tinggi ({summary})")
    else:
        scores["interface"] = 0.0
        details["interface"] = "UNKNOWN"

    # 4. Firewall (15%) - Basic protection check
    if firewall and isinstance(firewall, list):
        active_rules = [r for r in firewall if not r.get("disabled")]
        has_drop_invalid = any(is_invalid_drop_rule(r) for r in active_rules)
        has_input_rules = any(r.get("chain") == "input" for r in active_rules)
        if has_input_rules and has_drop_invalid:
            scores["firewall"] = 15.0
            details["firewall"] = "Filter rules & invalid drops aktif"
        elif has_input_rules:
            scores["firewall"] = 12.0
            details["firewall"] = "Input rules aktif"
        else:
            scores["firewall"] = 7.0
            details["firewall"] = "Rules minimal atau default"
    elif firewall == []:
        scores["firewall"] = 0.0
        details["firewall"] = "Tidak ada filter rules"
        issues.append("Tidak ada firewall filter rule — router tidak terlindungi")
        status_floor = _worse(status_floor, "WARNING")
    else:
        scores["firewall"] = 0.0
        details["firewall"] = "UNKNOWN"

    # 5. DNS (10%)
    if dns and isinstance(dns, dict):
        servers = dns.get("servers", []) + dns.get("dynamic_servers", [])
        allow_remote = dns.get("allow_remote_requests", False)
        if servers and not allow_remote:
            scores["dns"] = 10.0
            details["dns"] = f"DNS aktif ({len(servers)} servers, remote requests aman)"
        elif servers:
            scores["dns"] = 8.0
            details["dns"] = f"DNS aktif ({len(servers)} servers)"
        else:
            scores["dns"] = 4.0
            details["dns"] = "Server DNS kosong"
    else:
        scores["dns"] = 0.0
        details["dns"] = "UNKNOWN"

    # 6. DHCP (5%)
    if isinstance(dhcp, list):
        bound_count = sum(1 for d in dhcp if d.get("status") == "bound")
        scores["dhcp"] = 5.0
        details["dhcp"] = f"{bound_count} active leases"
    else:
        scores["dhcp"] = 0.0
        details["dhcp"] = "UNKNOWN"

    # 7. Resource Usage (10%) - RAM and HDD free space
    if system and isinstance(system, dict):
        mem_pct = system.get("memory", {}).get("usage_pct", 50)
        hdd_pct = system.get("hdd", {}).get("usage_pct", 50)
        if mem_pct < 75 and hdd_pct < 85:
            scores["resources"] = 10.0
            details["resources"] = f"RAM {mem_pct}%, Disk {hdd_pct}%"
        elif mem_pct < 90 and hdd_pct < 95:
            scores["resources"] = 6.0
            details["resources"] = f"RAM {mem_pct}%, Disk {hdd_pct}% (hampir penuh)"
        else:
            scores["resources"] = 2.0
            details["resources"] = f"RAM {mem_pct}%, Disk {hdd_pct}% (kritis)"
    else:
        scores["resources"] = 0.0
        details["resources"] = "UNKNOWN"

    total_score = round(sum(scores.values()))
    status = _worse(_status_for_score(total_score), status_floor)

    return {
        "score": total_score,
        "status": status,
        "status_emoji": _STATUS_EMOJI[status],
        "category_scores": scores,
        "details": details,
        "issues": issues,
    }
