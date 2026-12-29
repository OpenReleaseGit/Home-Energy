"""Unit tests for air-conditioner runtime auto-off helpers."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components" / "smart_dashboards"))

from ac_auto_off import (  # noqa: E402
    DEFAULT_MINUTES,
    MAX_MINUTES,
    apply_outlet_settings,
    coerce_enabled,
    duration_reached,
    normalize_minutes,
    parse_minutes,
    serialize_runtime,
    settings_from_outlet,
)


class AcAutoOffConfigTests(unittest.TestCase):
    def test_defaults_disabled_and_unset(self) -> None:
        item: dict = {}
        apply_outlet_settings(item, {})
        self.assertFalse(item["ac_auto_off_enabled"])
        self.assertIsNone(item["ac_auto_off_minutes"])
        self.assertEqual(settings_from_outlet({}), (False, None))

    def test_enabled_uses_default_duration(self) -> None:
        item: dict = {}
        apply_outlet_settings(item, {"ac_auto_off_enabled": True})
        self.assertTrue(item["ac_auto_off_enabled"])
        self.assertEqual(item["ac_auto_off_minutes"], DEFAULT_MINUTES)

    def test_enabled_clamps_duration(self) -> None:
        item: dict = {}
        apply_outlet_settings(
            item,
            {"ac_auto_off_enabled": True, "ac_auto_off_minutes": 5000},
        )
        self.assertEqual(item["ac_auto_off_minutes"], MAX_MINUTES)

    def test_disabled_keeps_valid_duration(self) -> None:
        item: dict = {}
        apply_outlet_settings(
            item,
            {"ac_auto_off_enabled": False, "ac_auto_off_minutes": 90},
        )
        self.assertFalse(item["ac_auto_off_enabled"])
        self.assertEqual(item["ac_auto_off_minutes"], 90)

    def test_rejects_non_positive_duration(self) -> None:
        self.assertIsNone(parse_minutes(0))
        self.assertIsNone(parse_minutes(-5))
        self.assertIsNone(parse_minutes("nope"))
        self.assertEqual(normalize_minutes(0, enabled=True), DEFAULT_MINUTES)

    def test_coerce_enabled(self) -> None:
        self.assertTrue(coerce_enabled(True))
        self.assertTrue(coerce_enabled("true"))
        self.assertFalse(coerce_enabled(False))
        self.assertFalse(coerce_enabled(None))
        self.assertFalse(coerce_enabled("false"))


class AcAutoOffTimerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 29, 13, 0, tzinfo=timezone.utc)

    def test_does_not_fire_before_limit(self) -> None:
        started = self.now - timedelta(minutes=59)
        self.assertFalse(duration_reached(started, self.now, 60))

    def test_fires_at_limit(self) -> None:
        started = self.now - timedelta(minutes=60)
        self.assertTrue(duration_reached(started, self.now, 60))

    def test_reset_when_never_started(self) -> None:
        self.assertFalse(duration_reached(None, self.now, 60))

    def test_serialize_runtime(self) -> None:
        payload = serialize_runtime(
            {"switch.ac": self.now},
            {"switch.ac"},
        )
        self.assertEqual(payload["held"], ["switch.ac"])
        self.assertTrue(payload["on_since"]["switch.ac"].startswith("2026-12-29T13:00:00"))


if __name__ == "__main__":
    unittest.main()
