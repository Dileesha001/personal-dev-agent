import unittest

from tests.test_cloud_state import Table
from personal_dev_agent.worker.cloud_journal import DynamoWorkerJournal
from personal_dev_agent.worker.cloud import CloudWorkerError


class CloudWorkerJournalTests(unittest.TestCase):
    def test_claim_survives_new_controller_and_cannot_replay(self):
        table = Table()
        journal = DynamoWorkerJournal(table, owner="owner")
        journal.prepare("a" * 32, binding="b" * 64, payload_sha256="c" * 64)
        journal.claim("a" * 32, "b" * 64)
        reopened = DynamoWorkerJournal(table, owner="owner")
        self.assertEqual(reopened.read("a" * 32)["state"], "dispatching")
        with self.assertRaises(CloudWorkerError):
            reopened.claim("a" * 32, "b" * 64)

    def test_foreign_owner_cannot_read_job(self):
        table = Table()
        journal = DynamoWorkerJournal(table, owner="owner")
        journal.prepare("a" * 32, binding="b" * 64, payload_sha256="c" * 64)
        with self.assertRaises(CloudWorkerError):
            DynamoWorkerJournal(table, owner="other").read("a" * 32)

    def test_lost_launch_record_does_not_restore_dispatch_permission(self):
        table = Table()
        journal = DynamoWorkerJournal(table, owner="owner")
        journal.prepare("a" * 32, binding="b" * 64, payload_sha256="c" * 64)
        journal.claim("a" * 32, "b" * 64)
        table.conflict = True
        with self.assertRaises(CloudWorkerError):
            journal.launched("a" * 32, "i-12345678")
        self.assertEqual(journal.read("a" * 32)["state"], "dispatching")
