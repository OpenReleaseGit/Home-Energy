"""Unit tests for ConEd payee parsing, discovery, and overdue comparison."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "custom_components" / "smart_dashboards"))

from coned_enforcement import (  # noqa: E402
    PHASE_ENFORCE,
    PHASE_GRACE,
    coned_enforcement_phase,
    coned_template_values,
    discover_payee_sensor,
    find_payee,
    format_coned_text,
    normalize_coned_config,
    normalize_room_coned,
    parse_payees,
    payee_days_past_due,
    payee_is_overdue,
    tts_message,
)


SAMPLE_ATTRS = {
    "friendly_name": "ConEd Connect Payee Summary",
    "bill_cycle_date": "12/16/2026",
    "bill_total": 317.14,
    "total_paid": 0,
    "bill_balance": 317.14,
    "bill_status": "unpaid",
    "month_range": "NOV - DEC",
    "payees": [
        {
            "name": "Brandon",
            "responsibility_percent": 50,
            "balance": 116.54,
            "amount_to_pay": 116.54,
            "credit": 0,
            "days_owing": 13,
            "amount_paid": 0,
            "amount_due": 116.54,
            "status": "underpaid",
            "share_of_bill": 116.58,
            "user_id": 1,
            "owing_since": "2026-12-16",
        },
        {
            "name": "Nigel",
            "responsibility_percent": 50,
            "balance": 200.6,
            "amount_to_pay": 200.6,
            "credit": 0,
            "days_owing": 105,
            "amount_paid": 0,
            "amount_due": 200.6,
            "status": "underpaid",
            "share_of_bill": 116.59,
            "user_id": 7,
            "owing_since": "2026-09-15",
        },
    ],
    "payee_names": "Brandon, Nigel",
    "payees_by_id": {
        "1": {
            "name": "Brandon",
            "balance": 116.54,
            "amount_due": 116.54,
            "amount_to_pay": 116.54,
            "share_of_bill": 116.58,
            "user_id": 1,
            "owing_since": "2026-12-16",
            "status": "underpaid",
        },
        "7": {
            "name": "Nigel",
            "balance": 200.6,
            "amount_due": 200.6,
            "amount_to_pay": 200.6,
            "share_of_bill": 116.59,
            "user_id": 7,
            "owing_since": "2026-09-15",
            "status": "underpaid",
        },
    },
    "unit_of_measurement": "USD",
    "device_class": "monetary",
}


def state(entity_id, raw, attrs):
    return SimpleNamespace(entity_id=entity_id, state=raw, attributes=attrs)


class ConedEnforcementTests(unittest.TestCase):
    def test_parse_payees_list_and_by_id(self):
        rows = parse_payees(SAMPLE_ATTRS)
        self.assertEqual(len(rows), 2)
        brandon = find_payee(rows, user_id="1")
        nigel = find_payee(rows, name="Nigel")
        self.assertIsNotNone(brandon)
        self.assertIsNotNone(nigel)
        self.assertEqual(brandon["name"], "Brandon")
        self.assertEqual(brandon["balance"], 116.54)
        self.assertEqual(brandon["share_of_bill"], 116.58)
        self.assertEqual(brandon["owing_since"], "2026-12-16")
        self.assertEqual(nigel["user_id"], "7")
        self.assertEqual(nigel["balance"], 200.6)
        self.assertEqual(nigel["days_owing"], 105)

    def test_parse_mapping_proxy_attributes(self):
        rows = parse_payees(MappingProxyType(SAMPLE_ATTRS))
        self.assertEqual(len(rows), 2)

    def test_parse_payees_by_id_only(self):
        rows = parse_payees({"payees_by_id": SAMPLE_ATTRS["payees_by_id"]})
        self.assertEqual({row["name"] for row in rows}, {"Brandon", "Nigel"})

    def test_overdue_uses_balance_against_share(self):
        rows = parse_payees(SAMPLE_ATTRS)
        brandon = find_payee(rows, user_id="1")
        nigel = find_payee(rows, user_id="7")
        self.assertFalse(payee_is_overdue(brandon))
        self.assertTrue(payee_is_overdue(nigel))

    def test_equal_share_is_not_overdue(self):
        self.assertFalse(
            payee_is_overdue({"balance": 116.58, "share_of_bill": 116.58})
        )

    def test_discover_prefers_payee_summary_sensor(self):
        found = discover_payee_sensor(
            [
                state("sensor.kitchen_power", "12", {"friendly_name": "Kitchen"}),
                state(
                    "sensor.coned_connect_payee_summary",
                    "317.14",
                    SAMPLE_ATTRS,
                ),
            ]
        )
        self.assertEqual(found, "sensor.coned_connect_payee_summary")

    def test_room_link_requires_person(self):
        linked = normalize_room_coned(
            {
                "presence_person_entity": "person.brandon",
                "coned_payee_id": "1",
                "coned_payee_name": "Brandon",
                "coned_mode": "force_off",
                "coned_watt_limit": 100,
            }
        )
        self.assertEqual(linked["coned_payee_id"], "1")
        self.assertEqual(linked["coned_mode"], "force_off")
        cleared = normalize_room_coned(
            {
                "presence_person_entity": "",
                "coned_payee_id": "1",
                "coned_payee_name": "Brandon",
            }
        )
        self.assertEqual(cleared["coned_payee_id"], "")
        self.assertEqual(cleared["coned_watt_limit"], 100)

    def test_normalize_coned_config(self):
        cfg = normalize_coned_config({"enabled": True, "payee_sensor": "not-a-sensor"})
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["payee_sensor"], "")
        self.assertEqual(cfg["enforce_after_days"], 7)
        self.assertTrue(cfg["notify_enabled"])
        custom = normalize_coned_config(
            {"enforce_after_days": 3, "notify_enabled": False, "grace_banner_title": "Pay now"}
        )
        self.assertEqual(custom["enforce_after_days"], 3)
        self.assertFalse(custom["notify_enabled"])
        self.assertEqual(custom["grace_banner_title"], "Pay now")

    def test_grace_then_enforce_after_configured_days(self):
        rows = parse_payees(SAMPLE_ATTRS)
        nigel = dict(find_payee(rows, user_id="7"))
        nigel["days_owing"] = 1
        self.assertEqual(coned_enforcement_phase(nigel, 7), PHASE_GRACE)
        nigel["days_owing"] = 6
        self.assertEqual(coned_enforcement_phase(nigel, 7), PHASE_GRACE)
        nigel["days_owing"] = 7
        self.assertEqual(coned_enforcement_phase(nigel, 7), PHASE_ENFORCE)
        nigel["days_owing"] = 105
        self.assertEqual(coned_enforcement_phase(nigel, 7), PHASE_ENFORCE)
        self.assertEqual(coned_enforcement_phase(nigel, 0), PHASE_ENFORCE)
        brandon = find_payee(rows, user_id="1")
        self.assertEqual(coned_enforcement_phase(brandon, 7), "")

    def test_missing_days_stays_in_grace(self):
        rows = parse_payees(SAMPLE_ATTRS)
        nigel = dict(find_payee(rows, user_id="7"))
        nigel.pop("days_owing", None)
        self.assertEqual(coned_enforcement_phase(nigel, 7), PHASE_GRACE)
        self.assertEqual(coned_enforcement_phase(nigel, 7, 0), PHASE_GRACE)
        self.assertEqual(coned_enforcement_phase(nigel, 7, 7), PHASE_ENFORCE)

    def test_banner_and_notify_templates_fill_days(self):
        rows = parse_payees(SAMPLE_ATTRS)
        nigel = dict(find_payee(rows, user_id="7"))
        nigel["days_owing"] = 3
        values = coned_template_values(
            person_name="Nigel",
            payee=nigel,
            room_name="Nigel Room",
            enforce_after_days=7,
        )
        body = format_coned_text(
            "Hi {person_name}, your ConEdison account is {days_past_due_phrase}.",
            values,
        )
        self.assertEqual(body, "Hi Nigel, your ConEdison account is 3 days past due.")
        self.assertEqual(values["days_until_enforcement"], 4)

    def test_tts_message_uses_prefix_and_name(self):
        msg = tts_message("Message from Home Energy.", "Brandon", 13)
        self.assertEqual(
            msg,
            "Message from Home Energy. This is an automated announcement. "
            "Hi Brandon, your ConEdison account is 13 days past due. "
            "Please check the ConEdison application on the smart home dashboard.",
        )
        self.assertIn("automated announcement", msg)
        self.assertIn("13 days past due", msg)

    def test_tts_message_singular_day_and_missing_days(self):
        one = tts_message("Message from Home Energy.", "Nigel", 1)
        self.assertIn("1 day past due", one)
        missing = tts_message("Message from Home Energy.", "Nigel")
        self.assertIn("your ConEdison account is past due.", missing)

    def test_payee_days_past_due_reads_sensor_days_owing(self):
        rows = parse_payees(SAMPLE_ATTRS)
        nigel = find_payee(rows, user_id="7")
        self.assertEqual(payee_days_past_due(nigel), 105)
        self.assertIsNone(payee_days_past_due({"name": "Nigel"}))


if __name__ == "__main__":
    unittest.main()
