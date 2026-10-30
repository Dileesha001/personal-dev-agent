import tempfile
import unittest
from pathlib import Path

from personal_dev_agent.live.limits import UsageLedger


class OperationalHealthTests(unittest.TestCase):
    def test_disabled_health_excludes_private_request_and_funding_data(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = UsageLedger(Path(directory) / "usage.sqlite3")
            with ledger._db() as db:
                db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)",
                           ("job", "private-request-content", 0, 1, 2, "running", 0))
            health = ledger.health()
            self.assertFalse(health["ready"])
            self.assertEqual(health["reason"], "live_disabled")
            self.assertEqual(health["jobs_by_state"], {"running": 1})
            self.assertNotIn("private-request-content", str(health))
            self.assertNotIn("funding_json", str(health))
            self.assertFalse(health["aws_spending_cap"])
