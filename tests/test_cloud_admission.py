import unittest
from unittest.mock import Mock

from personal_dev_agent.live.cloud_admission import admitted
from personal_dev_agent.live.limits import SHUTDOWN


class CloudAdmissionTests(unittest.TestCase):
    def test_missing_disabled_stale_foreign_and_expired_controls_deny(self):
        table = Mock()
        item = {"enabled": True, "generation": 1, "account_id": "145305170734", "funding_observed_at": 100,
                "funding_valid_until": 1000}
        table.get_item.return_value = {"Item": item}
        self.assertTrue(admitted(table, clock=lambda: 101))
        for key, value in (("enabled", False), ("account_id", "excluded"),
                           ("funding_observed_at", -1000), ("funding_observed_at", 500),
                           ("funding_valid_until", 100), ("funding_valid_until", "nan"),
                           ("funding_valid_until", "inf"), ("generation", 0), ("generation", "1"), ("generation", 1.5)):
            table.get_item.return_value = {"Item": {**item, key: value}}
            self.assertFalse(admitted(table, clock=lambda: 101))
        table.get_item.return_value = {}
        self.assertFalse(admitted(table, clock=lambda: 101))
        table.get_item.side_effect = OSError("unavailable")
        self.assertFalse(admitted(table))

    def test_fixed_shutdown_cannot_be_extended_by_control_data(self):
        table = Mock()
        table.get_item.return_value = {"Item": {"enabled": True, "account_id": "145305170734",
            "funding_observed_at": SHUTDOWN, "funding_valid_until": SHUTDOWN + 90000}}
        self.assertFalse(admitted(table, clock=lambda: SHUTDOWN))
