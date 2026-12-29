"""Con Edison payee share enforcement for linked rooms."""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

CONED_NOTICE = "Check the ConEdison application"
CONED_BANNER_TITLE = "Check the ConEdison application"
CONED_BANNER_BODY = (
    "Your ConEdison balance is higher than your current share of the bill. "
    "Open the Con Ed application to review and pay."
)
CONED_TTS_INTERVAL_SECONDS = 2 * 60 * 60
DEFAULT_WATT_LIMIT = 100
MIN_WATT_LIMIT = 50
MAX_WATT_LIMIT = 5000
DEFAULT_ENFORCE_AFTER_DAYS = 7
MIN_ENFORCE_AFTER_DAYS = 0
MAX_ENFORCE_AFTER_DAYS = 365
OVERDUE_EPSILON = 0.009
MODE_WATT_LIMIT = "watt_limit"
MODE_FORCE_OFF = "force_off"
VALID_MODES = (MODE_WATT_LIMIT, MODE_FORCE_OFF)
PHASE_GRACE = "grace"
PHASE_ENFORCE = "enforce"
DEFAULT_GRACE_BANNER_TITLE = "Please check the ConEdison application"
DEFAULT_GRACE_BANNER_BODY = (
    "Hi {person_name}, your ConEdison account is {days_past_due_phrase}. "
    "This room's appliance card is locked until the balance is back at or under your share. "
    "Room power limits start after {enforce_after_days} days."
)
DEFAULT_ENFORCE_BANNER_TITLE = "Check the ConEdison application"
DEFAULT_ENFORCE_BANNER_BODY = (
    "Hi {person_name}, your ConEdison account is {days_past_due_phrase}. "
    "Room power is now limited until you pay. "
    "Please check the ConEdison application on the smart home dashboard."
)
DEFAULT_NOTIFY_TITLE = "{notification_title} ConEdison reminder"
DEFAULT_NOTIFY_MESSAGE = (
    "Hi {person_name}, this is an automated reminder. "
    "Your ConEdison account is {days_past_due_phrase}. "
    "Please check the ConEdison application on the smart home dashboard."
)

_BALANCE_KEYS = (
    "balance",
    "amount_due",
    "amount_to_pay",
    "current_balance",
    "amount_owed",
    "remaining_balance",
    "remaining",
)
_NAME_KEYS = ("name", "payee_name", "payee")
_LIST_KEYS = ("payees", "payee_summaries", "payee_summary", "summary")
_SHARE_KEYS = ("share_of_bill", "share", "current_share")
_SKIP_FORCE_OFF_TYPES = frozenset({"smoke_alarm", "door", "window"})
_SKIP_WATT_CAP_TYPES = frozenset(
    {"stove", "microwave", "smoke_alarm", "door", "window"}
)


def _as_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _as_dict(value: Any) -> dict:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _money(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip().replace("$", "").replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _user_id(value: Any) -> str:
    text = _text(value)
    if text.endswith(".0") and text.replace(".", "", 1).isdigit():
        text = text[:-2]
    return text


def _first_money(row: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        if key in row:
            amount = _money(row.get(key))
            if amount is not None:
                return amount
    return None


def _payee_name(row: dict[str, Any]) -> str:
    for key in _NAME_KEYS:
        name = _text(row.get(key))
        if name:
            return name
    return ""


def _collect_payee_rows(attributes: Any, state: Any = None) -> list[dict[str, Any]]:
    attrs = dict(attributes) if isinstance(attributes, Mapping) else {}
    rows: list[dict[str, Any]] = []

    def take_list(value: Any) -> None:
        for item in _as_list(value):
            if isinstance(item, Mapping):
                rows.append(dict(item))

    def take_map(value: Any) -> None:
        mapping = _as_dict(value)
        for key, item in mapping.items():
            if isinstance(item, Mapping):
                merged = dict(item)
                if not _user_id(merged.get("user_id")):
                    merged["user_id"] = key
                rows.append(merged)

    for key in _LIST_KEYS:
        take_list(attrs.get(key))
    take_map(attrs.get("payees_by_id"))
    for key in ("latest", "bill", "data"):
        block = attrs.get(key)
        if isinstance(block, Mapping):
            for inner in ("payees", "payee_summaries"):
                take_list(block.get(inner))
            take_map(block.get("payees_by_id"))
    if not rows:
        take_list(state)
        take_map(state)
    return rows


def parse_payees(attributes: Any, state: Any = None) -> list[dict[str, Any]]:
    """Read payee rows from the Con Edison payee summary sensor."""
    found: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for raw_row in _collect_payee_rows(attributes, state):
        row = dict(raw_row)
        name = _payee_name(row)
        user_id = _user_id(row.get("user_id") or row.get("id") or row.get("payee_id"))
        if not name and not user_id:
            continue
        owed = _first_money(row, _BALANCE_KEYS)
        share = _first_money(row, _SHARE_KEYS)
        if owed is None and share is None:
            continue
        id_key = user_id.lower() if user_id else ""
        name_key = name.lower() if name else ""
        if id_key and id_key in seen_ids:
            continue
        if name_key and name_key in seen_names:
            continue
        if id_key:
            seen_ids.add(id_key)
        if name_key:
            seen_names.add(name_key)
        parsed = {
            "name": name or f"Payee {user_id}",
            "user_id": user_id,
            "balance": None if owed is None else round(owed, 2),
            "amount_due": _round_or_none(_money(row.get("amount_due"))),
            "amount_to_pay": _round_or_none(_money(row.get("amount_to_pay"))),
            "share_of_bill": None if share is None else round(share, 2),
            "responsibility_percent": _round_or_none(
                _money(row.get("responsibility_percent"))
            ),
            "amount_paid": _round_or_none(_money(row.get("amount_paid"))),
            "credit": _round_or_none(_money(row.get("credit"))),
            "days_owing": _int_or_none(row.get("days_owing")),
            "status": _text(row.get("status")),
            "owing_since": _text(row.get("owing_since")),
        }
        found.append(parsed)
    return found


def _round_or_none(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), 2)


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def payee_amount_owed(payee: dict[str, Any] | None) -> float | None:
    """Outstanding amount. Prefer balance, then amount_due, then amount_to_pay."""
    if not isinstance(payee, Mapping):
        return None
    return _first_money(dict(payee), ("balance", "amount_due", "amount_to_pay"))


def payee_is_overdue(payee: dict[str, Any] | None) -> bool:
    """True when the payee owes more than their current share of the bill."""
    owed = payee_amount_owed(payee)
    share = (
        _money(dict(payee).get("share_of_bill")) if isinstance(payee, Mapping) else None
    )
    if owed is None or share is None:
        return False
    return owed > (share + OVERDUE_EPSILON)


def find_payee(
    payees: list[dict[str, Any]],
    *,
    user_id: str = "",
    name: str = "",
) -> dict[str, Any] | None:
    wanted_id = _user_id(user_id)
    wanted_name = _text(name).lower()
    if wanted_id:
        for row in payees:
            if _user_id(row.get("user_id")) == wanted_id:
                return row
    if wanted_name:
        for row in payees:
            if _text(row.get("name")).lower() == wanted_name:
                return row
    return None


def _nested_has_share(attributes: dict[str, Any]) -> bool:
    for row in parse_payees(attributes):
        if row.get("share_of_bill") is not None:
            return True
    return False


def payee_sensor_score(entity_id: str, state: Any, attributes: Any) -> int:
    """Score how likely a sensor is the ConEd Connect payee summary."""
    attrs = dict(attributes) if isinstance(attributes, Mapping) else {}
    eid = _text(entity_id).lower()
    friendly = _text(attrs.get("friendly_name")).lower()
    score = 0
    if "payee summary" in friendly or "coned connect payee" in friendly:
        score += 50
    if "payee" in friendly and any(
        token in friendly for token in ("coned", "con ed", "conedison", "con edison")
    ):
        score += 30
    if "payee" in eid and any(token in eid for token in ("coned", "con_ed", "conedison")):
        score += 20
    elif "payee_summary" in eid or "payee-summary" in eid:
        score += 15
    if "payees" in attrs:
        score += 20
    if "payees_by_id" in attrs:
        score += 20
    if "bill_cycle_date" in attrs:
        score += 10
    if _nested_has_share(attrs):
        score += 15
    raw_state = _text(state).lower()
    if raw_state in ("unavailable", "unknown"):
        score -= 5
    return score


def discover_payee_sensor(
    states: list[Any],
    preferred: str = "",
) -> str:
    """Return the best payee summary sensor entity id, or empty if none match."""
    preferred_id = _text(preferred)
    scored: list[tuple[int, str]] = []
    preferred_score = 0
    for state in states or []:
        entity_id = _text(getattr(state, "entity_id", "") or "")
        if not entity_id.startswith("sensor."):
            continue
        attrs = getattr(state, "attributes", {}) or {}
        score = payee_sensor_score(entity_id, getattr(state, "state", None), attrs)
        if score < 30:
            continue
        scored.append((score, entity_id))
        if preferred_id and entity_id == preferred_id:
            preferred_score = score
    if preferred_id and preferred_score >= 30:
        return preferred_id
    if not scored:
        return ""
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored[0][1]


def sensor_is_ready(state: Any) -> bool:
    if state is None:
        return False
    raw = _text(getattr(state, "state", "")).lower()
    if raw in ("unavailable", "unknown"):
        return False
    attrs = getattr(state, "attributes", {}) or {}
    return payee_sensor_score(
        getattr(state, "entity_id", ""), getattr(state, "state", None), attrs
    ) >= 30 or bool(parse_payees(attrs, getattr(state, "state", None)))


def clamp_watt_limit(value: Any, default: int = DEFAULT_WATT_LIMIT) -> int:
    try:
        watts = int(value)
    except (TypeError, ValueError):
        watts = default
    return max(MIN_WATT_LIMIT, min(MAX_WATT_LIMIT, watts))


def normalize_room_coned(room: dict[str, Any] | None) -> dict[str, Any]:
    src = dict(room) if isinstance(room, Mapping) else {}
    person = _text(src.get("presence_person_entity"))
    payee_id = _user_id(src.get("coned_payee_id"))
    payee_name = _text(src.get("coned_payee_name"))[:80]
    mode = _text(src.get("coned_mode")).lower() or MODE_WATT_LIMIT
    if mode not in VALID_MODES:
        mode = MODE_WATT_LIMIT
    watts = clamp_watt_limit(src.get("coned_watt_limit"), DEFAULT_WATT_LIMIT)
    if not person.startswith("person."):
        payee_id = ""
        payee_name = ""
    return {
        "coned_payee_id": payee_id,
        "coned_payee_name": payee_name,
        "coned_mode": mode,
        "coned_watt_limit": watts,
    }


def clamp_enforce_after_days(
    value: Any, default: int = DEFAULT_ENFORCE_AFTER_DAYS
) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = default
    return max(MIN_ENFORCE_AFTER_DAYS, min(MAX_ENFORCE_AFTER_DAYS, days))


def _template_text(value: Any, default: str) -> str:
    text = _text(value)
    return text if text else default


def normalize_coned_config(raw: Any) -> dict[str, Any]:
    """Keep the Integrations settings in a stable shape."""
    src = dict(raw) if isinstance(raw, Mapping) else {}
    sensor = _text(src.get("payee_sensor"))
    if sensor and not sensor.startswith("sensor."):
        sensor = ""
    notify_enabled = src.get("notify_enabled", True)
    if isinstance(notify_enabled, str):
        notify_enabled = notify_enabled.strip().lower() in ("true", "yes", "1", "on")
    return {
        "enabled": bool(src.get("enabled", False)),
        "payee_sensor": sensor,
        "enforce_after_days": clamp_enforce_after_days(
            src.get("enforce_after_days", DEFAULT_ENFORCE_AFTER_DAYS)
        ),
        "notify_enabled": bool(notify_enabled),
        "grace_banner_title": _template_text(
            src.get("grace_banner_title"), DEFAULT_GRACE_BANNER_TITLE
        ),
        "grace_banner_body": _template_text(
            src.get("grace_banner_body"), DEFAULT_GRACE_BANNER_BODY
        ),
        "enforce_banner_title": _template_text(
            src.get("enforce_banner_title"), DEFAULT_ENFORCE_BANNER_TITLE
        ),
        "enforce_banner_body": _template_text(
            src.get("enforce_banner_body"), DEFAULT_ENFORCE_BANNER_BODY
        ),
        "notify_title": _template_text(src.get("notify_title"), DEFAULT_NOTIFY_TITLE),
        "notify_message": _template_text(
            src.get("notify_message"), DEFAULT_NOTIFY_MESSAGE
        ),
    }


def room_id_of(room: dict) -> str:
    rid = room.get("id")
    if rid is not None and str(rid).strip():
        return str(rid).strip()
    return str(room.get("name") or "").strip().lower().replace(" ", "_")


def room_person(room: dict) -> str:
    person = _text(room.get("presence_person_entity"))
    return person if person.startswith("person.") else ""


def room_has_payee_link(room: dict) -> bool:
    if not room_person(room):
        return False
    return bool(_user_id(room.get("coned_payee_id")) or _text(room.get("coned_payee_name")))


def controllable_switches(room: dict, *, force_off: bool = False) -> list[str]:
    """Outlet and appliance controls that ConEd enforcement may switch."""
    skip = _SKIP_FORCE_OFF_TYPES if force_off else _SKIP_WATT_CAP_TYPES
    found: list[str] = []
    seen: set[str] = set()
    for outlet in room.get("outlets") or []:
        if not isinstance(outlet, dict):
            continue
        if str(outlet.get("type") or "") in skip:
            continue
        for key in ("plug1_switch", "plug2_switch", "switch_entity", "diffuser_switch"):
            eid = _text(outlet.get(key))
            if not eid.startswith(("switch.", "fan.")):
                continue
            if eid in seen:
                continue
            seen.add(eid)
            found.append(eid)
    return found


def payee_days_past_due(payee: dict[str, Any] | None) -> int | None:
    """Return how many days the payee has been owing, if known."""
    if not isinstance(payee, dict):
        return None
    days = payee.get("days_owing")
    if days is None or days == "":
        return None
    try:
        value = int(float(days))
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value


def _days_past_due_phrase(days_past_due: int | None) -> str:
    if days_past_due is None:
        return "past due"
    if days_past_due == 0:
        return "past due as of today"
    if days_past_due == 1:
        return "1 day past due"
    return f"{days_past_due} days past due"


def tts_message(
    prefix: str, person_name: str, days_past_due: int | None = None
) -> str:
    lead = _text(prefix) or "Message from Home Energy."
    name = _text(person_name) or "there"
    due = _days_past_due_phrase(days_past_due)
    return (
        f"{lead} This is an automated announcement. "
        f"Hi {name}, your ConEdison account is {due}. "
        "Please check the ConEdison application on the smart home dashboard."
    )


def coned_enforcement_phase(
    payee: dict[str, Any] | None,
    enforce_after_days: Any = DEFAULT_ENFORCE_AFTER_DAYS,
    days_late: int | None = None,
) -> str:
    """Grace locks the appliance card; enforce applies the current power logic."""
    if not payee_is_overdue(payee):
        return ""
    after = clamp_enforce_after_days(enforce_after_days)
    if after <= 0:
        return PHASE_ENFORCE
    days = payee_days_past_due(payee) if days_late is None else days_late
    if days is None:
        days = 0
    if days < after:
        return PHASE_GRACE
    return PHASE_ENFORCE


class _SafeFormat(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def format_coned_text(template: str, values: dict[str, Any] | None = None) -> str:
    text = _text(template)
    if not text:
        return ""
    payload = _SafeFormat()
    for key, value in (values or {}).items():
        payload[str(key)] = "" if value is None else value
    try:
        return text.format_map(payload)
    except (ValueError, TypeError):
        return text


def coned_template_values(
    *,
    person_name: str = "",
    payee: dict[str, Any] | None = None,
    room_name: str = "",
    enforce_after_days: Any = DEFAULT_ENFORCE_AFTER_DAYS,
    notification_title: str = "Home Energy",
    days_late: int | None = None,
) -> dict[str, Any]:
    payee = payee if isinstance(payee, dict) else {}
    days = payee_days_past_due(payee) if days_late is None else days_late
    after = clamp_enforce_after_days(enforce_after_days)
    remaining = after if days is None else max(0, after - days)
    owed = payee_amount_owed(payee)
    share = payee.get("share_of_bill")
    return {
        "person_name": _text(person_name) or _text(payee.get("name")) or "there",
        "payee_name": _text(payee.get("name")) or _text(person_name) or "there",
        "room_name": _text(room_name),
        "days_past_due": "" if days is None else days,
        "days_past_due_phrase": _days_past_due_phrase(days),
        "days_until_enforcement": remaining,
        "enforce_after_days": after,
        "balance": "" if owed is None else f"{owed:.2f}",
        "share_of_bill": "" if share is None else share,
        "notification_title": _text(notification_title) or "Home Energy",
    }


def load_json(path: str) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, TypeError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def save_json(path: str, payload: dict[str, Any]) -> None:
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)


def snapshot_from_states(hass_states: Any) -> list[Any]:
    """Normalize hass.states or a list of state objects."""
    if hass_states is None:
        return []
    if hasattr(hass_states, "async_all"):
        try:
            return list(hass_states.async_all())
        except Exception:
            return []
    if isinstance(hass_states, dict):
        return list(hass_states.values())
    if isinstance(hass_states, list):
        return hass_states
    return []
