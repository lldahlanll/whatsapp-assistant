"""Compact Tool Result Formatter.

Transforms raw API JSON responses (MikroTik, Finance) into compact internal representations,
filtering out unnecessary keys, passwords, and noise before sending to the LLM.
Enforces MAX_TOOL_RESULT_CHARS protection.
"""

from __future__ import annotations

import json
from typing import Any


def compact_tool_result(tool_name: str, raw_output: str, max_chars: int = 1000) -> str:
    """Format and compact raw tool output string into lightweight JSON/text for LLM.

    Args:
        tool_name: Name of the tool executed.
        raw_output: Raw JSON or text output from tool executor.
        max_chars: Maximum character limit budget.

    Returns:
        Compacted string representation within max_chars.
    """
    if not raw_output:
        return json.dumps({"status": "ok", "result": None})

    try:
        data = json.loads(raw_output)
    except Exception:
        # Non-JSON raw text output
        return _truncate_string(raw_output, max_chars)

    if not isinstance(data, dict):
        return _truncate_string(json.dumps(data, ensure_ascii=False), max_chars)

    # If already an error response, preserve error message
    if data.get("status") == "error":
        compact_err = {
            "status": "error",
            "error": data.get("error") or data.get("message") or "Unknown error",
        }
        return json.dumps(compact_err, ensure_ascii=False)

    # Domain specific compacting
    if tool_name.startswith("mikrotik_"):
        compacted_obj = _compact_mikrotik_result(tool_name, data)
        _fit_mikrotik_lists(compacted_obj, max_chars)
    elif tool_name.startswith("finance_"):
        compacted_obj = _compact_finance_result(tool_name, data)
    else:
        compacted_obj = _strip_empty_keys(data)

    compact_json = json.dumps(compacted_obj, ensure_ascii=False)
    return _truncate_string(compact_json, max_chars)


def _compact_mikrotik_result(tool_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Compact MikroTik executor output ``{"status": ..., "data": <payload>}``.

    Payloads are shaped per tool so that the essentials (scores, totals, newest
    entries) fit the char budget instead of being cut mid-JSON by truncation.
    """
    payload = data.get("data")

    if tool_name == "mikrotik_get_health" and isinstance(payload, dict):
        data["data"] = _compact_health(payload)

    # Logs arrive newest-first: keep the newest entries.
    elif tool_name == "mikrotik_get_logs" and isinstance(payload, list):
        data["data"] = {
            "logs": [
                {"time": e.get("time"), "topics": e.get("topics"), "message": str(e.get("message", ""))[:120]}
                for e in payload[:6]
                if isinstance(e, dict)
            ],
            "total_log_count": len(payload),
        }

    elif tool_name == "mikrotik_get_dhcp_leases" and isinstance(payload, dict):
        devices = payload.get("devices") or []
        if isinstance(devices, list) and len(devices) > 10:
            payload["devices"] = devices[:10]
            payload["has_more"] = True

    # Strip passwords, credentials, sensitive config if present
    return _strip_sensitive_keys(data)


def _fit_mikrotik_lists(obj: dict[str, Any], max_chars: int) -> None:
    """Drop trailing list items (devices / logs) until the JSON fits ``max_chars``.

    Keeps the result valid JSON with its totals intact, instead of letting the final
    character truncation cut it mid-object.
    """
    payload = obj.get("data")
    if not isinstance(payload, dict):
        return
    for key in ("devices", "logs"):
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        while items and len(json.dumps(obj, ensure_ascii=False)) > max_chars:
            items.pop()
            payload["has_more"] = True


def _compact_health(report: dict[str, Any]) -> dict[str, Any]:
    """Keep the health facts an answer needs; drop raw byte counts and timestamps."""
    system = report.get("system") or {}
    score = report.get("health_score") or {}
    return {
        "health_score": {
            "score": score.get("score"),
            "status": score.get("status"),
            "issues": score.get("issues") or [],
            "details": score.get("details") or {},
        },
        "system": {
            "board": system.get("board_name"),
            "version": system.get("version"),
            "uptime": system.get("uptime"),
            "cpu_load_pct": system.get("cpu_load"),
            "ram_usage_pct": (system.get("memory") or {}).get("usage_pct"),
            "disk_usage_pct": (system.get("hdd") or {}).get("usage_pct"),
            "temperature_c": system.get("temperature"),
        },
        "running_interfaces": report.get("running_interfaces"),
        "interfaces_count": report.get("interfaces_count"),
        "active_dhcp_count": report.get("active_dhcp_count"),
        "firewall_rules_count": report.get("firewall_rules_count"),
    }


def _compact_finance_result(tool_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Compact Finance API response object."""
    # Filter transaction lists: limit to top 5 items
    if "transactions" in data and isinstance(data["transactions"], list):
        txs = data["transactions"]
        compact_txs = []
        for tx in txs[:5]:
            if isinstance(tx, dict):
                compact_txs.append({
                    "id": tx.get("id"),
                    "amount": tx.get("amount"),
                    "type": tx.get("type"),
                    "desc": tx.get("description"),
                    "account": tx.get("account_name"),
                    "date": str(tx.get("created_at", ""))[:10],
                })
        data["transactions"] = compact_txs

    return _strip_empty_keys(data)


def _strip_sensitive_keys(data: dict[str, Any]) -> dict[str, Any]:
    """Remove passwords, secrets, and raw tokens from dictionary recursively."""
    sensitive_words = {"password", "secret", "token", "passphrase", "api_key"}
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if any(sw in k.lower() for sw in sensitive_words):
            continue
        if isinstance(v, dict):
            cleaned[k] = _strip_sensitive_keys(v)
        elif isinstance(v, list):
            cleaned[k] = [
                _strip_sensitive_keys(item) if isinstance(item, dict) else item
                for item in v
            ]
        else:
            cleaned[k] = v
    return cleaned


def _strip_empty_keys(data: dict[str, Any]) -> dict[str, Any]:
    """Remove None and empty string values to save characters."""
    return {k: v for k, v in data.items() if v is not None and v != ""}


def _truncate_string(text: str, max_chars: int) -> str:
    """Truncate text safely at max_chars budget."""
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 18] + "... [truncated]"
