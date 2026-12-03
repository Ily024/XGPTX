"""Sanitize and classify durable capability-probe evidence.

Adapters already bound their own output, but this module is the Core-owned
persistence boundary. It keeps only an allowlist of non-identifying fields,
drops raw command/shell output, and derives honest probe/transport labels so a
reloaded dashboard can prove how a capability was checked.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

_MAX_JSON_CHARS = 4096
_MAX_LIST_ITEMS = 8
_DROP = object()
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PACKAGE = re.compile(r"^[A-Za-z0-9._-]{1,96}$")

_BOOL_KEYS = frozenset(
    {
        "cached",
        "contents_read",
        "default",
        "camera_available",
        "enabled",
        "interactive",
        "location_available",
        "storage_api",
        "notification",
        "prefix_visible",
        "read_binary",
        "roaming",
        "screen_on",
        "termux_api_installed",
        "termux_shared_storage_linked",
        "toast",
        "torch",
        "validated",
        "vibrate",
        "wake_lock_available",
        "write_binary",
    }
)
_INT_RANGES: dict[str, tuple[int, int]] = {
    "camera_count": (0, 16),
    "engine_count": (0, 64),
    "level": (0, 100),
    "link_speed_mbps": (0, 10_000),
    "notification_count": (0, 1000),
    "scale": (1, 10_000),
    "sensor_count": (0, 256),
    "max_volume": (0, 10_000),
    "min_volume": (0, 10_000),
    "percentage": (0, 100),
    "rssi_dbm": (-150, 0),
    "signal_rsrp_dbm": (-200, 0),
    "volume": (0, 10_000),
}
_FLOAT_RANGES: dict[str, tuple[float, float]] = {
    "free_gb": (0.0, 1_000_000.0),
    "free_mb": (0.0, 10_000_000.0),
    "temperature_c": (-50.0, 120.0),
    "total_gb": (0.0, 1_000_000.0),
    "total_mb": (0.0, 10_000_000.0),
    "used_mb": (0.0, 10_000_000.0),
    "used_percent": (0.0, 100.0),
}
_TEXT_LIMITS: dict[str, int] = {
    "active_default_network": 16,
    "android_version": 16,
    "architecture": 64,
    "bridge": 24,
    "checked_at": 48,
    "data_registration": 32,
    "diagnosis": 64,
    "environment": 32,
    "fallback": 24,
    "health": 32,
    "ip": 45,
    "label": 80,
    "manufacturer": 64,
    "model": 64,
    "name": 80,
    "network_operator_name": 64,
    "network_type": 32,
    "note": 160,
    "package": 96,
    "phone_type": 32,
    "plugged": 32,
    "location_provider": 32,
    "primary_failure": 160,
    "primary_transport": 24,
    "remediation": 48,
    "remediation_command": 96,
    "sdk": 16,
    "sim_state": 32,
    "ssid": 64,
    "status": 32,
    "stream": 32,
    "supplicant_state": 32,
    "termux_version": 32,
    "transport": 24,
    "uid": 96,
    "voice_registration": 32,
    "wakefulness": 24,
}
_ALLOWED_KEYS = frozenset(
    set(_BOOL_KEYS)
    | set(_INT_RANGES)
    | set(_FLOAT_RANGES)
    | set(_TEXT_LIMITS)
    | {
        "data_registration",
        "engines",
        "engine_count",
        "missing",
        "packages",
        "remediation_steps",
        "streams",
        "tts",
    }
)


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL.sub(" ", value).strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def _scalar(key: str, value: Any) -> Any:
    if value is None and key in _TEXT_LIMITS:
        return None
    if key in _BOOL_KEYS:
        return value if isinstance(value, bool) else _DROP
    if key in _INT_RANGES:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return _DROP
        if isinstance(value, float) and not math.isfinite(value):
            return _DROP
        low, high = _INT_RANGES[key]
        return max(low, min(high, int(value)))
    if key in _FLOAT_RANGES:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return _DROP
        number = float(value)
        if not math.isfinite(number):
            return _DROP
        low, high = _FLOAT_RANGES[key]
        return round(max(low, min(high, number)), 2)
    if key in _TEXT_LIMITS:
        return _text(value, _TEXT_LIMITS[key])
    return _DROP


def _package_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    packages: list[str] = []
    for item in value[:_MAX_LIST_ITEMS]:
        text = _text(item, 96)
        if text and _PACKAGE.fullmatch(text):
            packages.append(text)
    return packages


def _step_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    steps: list[str] = []
    for item in value[:_MAX_LIST_ITEMS]:
        text = _text(item, 160)
        if text:
            steps.append(text)
    return steps


def _dict_list(value: Any, fields: tuple[str, ...]) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    rows: list[dict[str, Any]] = []
    for item in value[:_MAX_LIST_ITEMS]:
        if not isinstance(item, dict):
            continue
        row: dict[str, Any] = {}
        for field in fields:
            if field not in item:
                continue
            cleaned = _scalar(field, item[field])
            if cleaned is not _DROP:
                row[field] = cleaned
        if row:
            rows.append(row)
    return rows


def _nested(key: str, value: Any) -> Any:
    if key == "streams":
        return _dict_list(value, ("stream", "volume", "max_volume", "min_volume"))
    if key == "engines":
        return _dict_list(value, ("name", "label", "default"))
    if key == "tts":
        if value is None:
            return None
        if not isinstance(value, dict):
            return _DROP
        result: dict[str, Any] = {}
        if "engine_count" in value:
            count = _scalar("engine_count", value["engine_count"])
            if count is not _DROP:
                result["engine_count"] = count
        if "engines" in value:
            result["engines"] = _nested("engines", value["engines"])
        return result
    if key == "packages":
        if isinstance(value, dict):
            result = {}
            for name, enabled in list(value.items())[:_MAX_LIST_ITEMS]:
                if isinstance(name, str) and _PACKAGE.fullmatch(name[:96]) and isinstance(
                    enabled, bool
                ):
                    result[name[:96]] = enabled
            return result
        return _package_list(value)
    if key == "missing":
        return _package_list(value)
    if key == "remediation_steps":
        return _step_list(value)
    return _DROP


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str))


def sanitize_capability_evidence(detail: Any) -> dict[str, Any] | None:
    """Return a bounded allowlist copy, or None when no probe detail exists."""
    if not isinstance(detail, dict):
        return None
    cleaned: dict[str, Any] = {}
    nested_keys = {"streams", "engines", "tts", "packages", "missing", "remediation_steps"}
    for key, value in detail.items():
        if key not in _ALLOWED_KEYS:
            continue
        result = _nested(key, value) if key in nested_keys else _scalar(key, value)
        if result is not _DROP:
            cleaned[key] = result
    while cleaned and _size(cleaned) > _MAX_JSON_CHARS:
        largest = max(cleaned, key=lambda key: _size(cleaned[key]))
        del cleaned[largest]
    return cleaned


def probe_kind_for(detail: dict[str, Any] | None, adapter: str) -> str:
    """Classify how a capability was probed, never from a raw secret field."""
    if not isinstance(detail, dict):
        return "none"
    if detail.get("transport") == "shizuku" and detail.get("primary_transport") == "termux-api":
        return "shizuku-fallback"
    if adapter == "shizuku-rish":
        return "shizuku"
    if adapter == "termux-api":
        return "hybrid" if "streams" in detail and "tts" in detail else "termux-api"
    if adapter == "termux-host":
        return "native"
    return "none"


def transport_for(detail: dict[str, Any] | None, adapter: str) -> str:
    """Return the durable transport label shown by the dashboard."""
    if isinstance(detail, dict):
        explicit = _text(detail.get("transport"), 24)
        if explicit:
            return explicit
        if detail.get("bridge") == "rish":
            return "rish"
    if adapter == "termux-api":
        return "termux-api"
    if adapter == "termux-host":
        return "host"
    if adapter == "shizuku-rish":
        return "rish"
    return "none"


def encode_evidence(detail: dict[str, Any] | None) -> str | None:
    if detail is None:
        return None
    return json.dumps(detail, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def decode_evidence(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None
