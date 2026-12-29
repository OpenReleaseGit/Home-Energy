"""Air-conditioner runtime auto-off helpers.

Mini-split (AC) outlets can turn themselves off after they have been on
continuously for a configured number of minutes. This module holds the
pure config and timer math so the energy monitor and tests can share it.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

DEFAULT_MINUTES = 60
MIN_MINUTES = 1
MAX_MINUTES = 1440  # 24 hours


def coerce_enabled(value: Any) -> bool:
    """True only when auto-off is explicitly enabled."""
    if value is True:
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1", "on")
    return False


def parse_minutes(value: Any) -> int | None:
    """Return a positive duration in minutes, or None when unset/invalid."""
    if value is None or value == "":
        return None
    try:
        minutes = int(value) if isinstance(value, (int, float)) else int(str(value).strip())
    except (TypeError, ValueError):
        return None
    if minutes < MIN_MINUTES:
        return None
    return min(MAX_MINUTES, minutes)


def normalize_minutes(value: Any, *, enabled: bool) -> int | None:
    """Clamp duration for storage. Enabled auto-off always gets a usable value."""
    parsed = parse_minutes(value)
    if enabled:
        return parsed if parsed is not None else DEFAULT_MINUTES
    return parsed


def apply_outlet_settings(item: dict[str, Any], outlet: dict[str, Any]) -> None:
    """Copy validated auto-off fields onto a minisplit config item."""
    enabled = coerce_enabled(outlet.get("ac_auto_off_enabled"))
    item["ac_auto_off_enabled"] = enabled
    item["ac_auto_off_minutes"] = normalize_minutes(
        outlet.get("ac_auto_off_minutes"),
        enabled=enabled,
    )


def settings_from_outlet(outlet: dict[str, Any] | None) -> tuple[bool, int | None]:
    """Return (enabled, minutes) for a stored minisplit outlet."""
    if not isinstance(outlet, dict):
        return False, None
    enabled = coerce_enabled(outlet.get("ac_auto_off_enabled"))
    minutes = normalize_minutes(outlet.get("ac_auto_off_minutes"), enabled=enabled)
    if not enabled:
        return False, minutes
    return True, minutes


def duration_reached(on_since: datetime | None, now: datetime, minutes: int | None) -> bool:
    """True when the AC has been continuously on for at least ``minutes``."""
    if on_since is None or minutes is None or minutes < MIN_MINUTES:
        return False
    try:
        elapsed = (now - on_since).total_seconds()
    except TypeError:
        return False
    return elapsed >= (minutes * 60)


def serialize_runtime(
    on_since: dict[str, datetime],
    held: set[str],
) -> dict[str, Any]:
    """JSON-safe snapshot of on-since timestamps and keep-on holds."""
    stamped: dict[str, str] = {}
    for switch_id, when in on_since.items():
        if not switch_id or when is None:
            continue
        stamped[str(switch_id)] = when.isoformat()
    return {
        "on_since": stamped,
        "held": sorted(str(eid) for eid in held if eid),
    }
