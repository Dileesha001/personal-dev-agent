import unittest

from tests.test_cloud_state import Table
from personal_dev_agent.worker.cloud_journal import DynamoWorkerJournal
from personal_dev_agent.worker.cloud import CloudWorkerError


class CloudWorkerJournalTests(unittest.TestCase):
    def test_completion_requires_cleanup_and_is_immutable_and_non_replayable(self):
        journal = DynamoWorkerJournal(Table(), owner="owner")
        job = "a" * 32
        journal.prepare(job, binding="b" * 64, payload_sha256="c" * 64)
        journal.claim(job, "b" * 64)
        journal.launched(job, "i-12345678")
        arguments = dict(instance_id="i-12345678", status="completed", receipt_sha256="d" * 64)
        with self.assertRaises(CloudWorkerError):
            journal.finish(job, **arguments, cleanup_confirmed=False)
        journal.finish(job, **arguments, cleanup_confirmed=True)
        journal.finish(job, **arguments, cleanup_confirmed=True)
        journal.cancel_requested(job)
        self.assertEqual(journal.read(job)["state"], "completed")
        with self.assertRaises(CloudWorkerError):
            journal.finish(job, **{**arguments, "status": "cancelled"}, cleanup_confirmed=True)
        with self.assertRaises(CloudWorkerError):
            journal.claim(job, "b" * 64)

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
