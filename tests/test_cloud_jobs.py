import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.web.cloud_jobs import CloudBrowserJobs, consume_job
from personal_dev_agent.state.cloud import CloudStateStore
from tests.test_cloud_state import Table


class CloudJobTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service = AgentService(Settings(workspace=Path(temporary.name)),
            CloudStateStore(Table(), owner_id="owner"))
        self.queue = Mock()
        self.controller = CloudBrowserJobs(self.service, self.queue, "queue")

    def test_duplicate_delivery_completes_once_and_queue_contains_only_reference(self):
        job = self.controller.submit("hello", request_id="request")
        body = self.queue.send_message.call_args.kwargs["MessageBody"]
        self.assertEqual(json.loads(body), {"job_id": job["id"]})
        completed = consume_job(self.service, body)
        self.assertEqual(completed["status"], "completed")
        again = consume_job(self.service, body)
        self.assertEqual(again["snapshot"], completed["snapshot"])

    def test_lost_send_response_leaves_saved_job_and_retry_uses_same_identity(self):
        self.queue.send_message.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.controller.submit("hello", request_id="request")
        saved = self.service.store.find_request("request")
        self.queue.send_message.side_effect = None
        retried = self.controller.submit("hello", request_id="request")
        self.assertEqual(saved["id"], retried["id"])

    def test_cancel_before_delivery_prevents_execution(self):
        job = self.controller.submit("hello", request_id="request")
        self.controller.cancel(job["id"])
        body = self.queue.send_message.call_args.kwargs["MessageBody"]
        self.assertEqual(consume_job(self.service, body)["status"], "cancelled")
