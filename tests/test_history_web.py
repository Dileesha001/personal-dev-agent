import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.web.server import Handler
from personal_dev_agent.web.auth import OwnerAuth


class HistoryWebTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.config = Settings(workspace=Path(self.temporary.name))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.service = AgentService(self.config)
        self.server.auth = OwnerAuth("test-owner-secret-" * 3)
        self.cookie = "agent_session=" + self.server.auth.login("test-owner-secret-" * 3)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)

        original_request = self.connection.request
        def authenticated_request(method, url, body=None, headers=None):
            original_request(method, url, body, {"Cookie": self.cookie, **(headers or {})})
        self.connection.request = authenticated_request

    def tearDown(self):
        self.connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temporary.cleanup()

    def exchange(self, method, path, payload=None, headers=None):
        body = None if payload is None else json.dumps(payload)
        self.connection.request(method, path, body, headers or {"Content-Type": "application/json"})
        response = self.connection.getresponse()
        return response.status, json.loads(response.read())

    def test_chat_history_retry_and_reopen_use_durable_job(self):
        payload = {"message": "hello", "request_id": "web-stable"}
        status, original = self.exchange("POST", "/api/chat", payload)
        self.assertEqual(status, 200)
        self.assertIn("offline mock", original["reply"])
        self.server.service = AgentService(self.config)
        status, retry = self.exchange("POST", "/api/chat", payload)
        self.assertEqual(status, 200)
        self.assertEqual(original["job_id"], retry["job_id"])
        status, history = self.exchange("GET", "/api/conversations")
        self.assertEqual(status, 200)
        self.assertEqual(len(history), 1)
        status, job = self.exchange("GET", "/api/jobs/" + original["job_id"])
        self.assertEqual(status, 200)
        self.assertEqual(job["status"], "completed")
        self.assertNotIn("run_id", job)
        self.assertNotIn("fingerprint", job)

    def test_delete_checks_origin_and_cascades_history(self):
        _, record = self.exchange("POST", "/api/chat", {"message": "temporary conversation"})
        path = "/api/conversations/" + record["conversation_id"]
        status, _ = self.exchange("DELETE", path, headers={"Origin": "https://example.com"})
        self.assertEqual(status, 403)
        status, _ = self.exchange("GET", path)
        self.assertEqual(status, 200)
        status, deleted = self.exchange("DELETE", path)
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])
        status, _ = self.exchange("GET", path)
        self.assertEqual(status, 404)
        status, _ = self.exchange("GET", "/api/jobs/" + record["job_id"])
        self.assertEqual(status, 404)

    def test_conflicts_and_active_job_deletion_are_rejected(self):
        self.exchange("POST", "/api/chat", {"message": "first", "request_id": "used-request"})
        status, _ = self.exchange("POST", "/api/chat", {"message": "changed", "request_id": "used-request"})
        self.assertEqual(status, 409)
        row, _ = self.server.service.store.create_job("queued", scope={})
        status, _ = self.exchange("DELETE", "/api/conversations/" + row["conversation_id"])
        self.assertEqual(status, 409)
        status, _ = self.exchange("GET", "/api/conversations", headers={"Host": "example.com"})
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
