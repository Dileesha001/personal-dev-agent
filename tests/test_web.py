import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import os
from unittest.mock import patch

from personal_dev_agent.web.server import Handler
from personal_dev_agent.web.auth import OwnerAuth


class WebTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.auth = OwnerAuth("test-owner-secret-" * 3)
        self.cookie = "agent_session=" + self.server.auth.login("test-owner-secret-" * 3)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)

        original_request = self.connection.request
        def authenticated_request(method, url, body=None, headers=None):
            original_request(method, url, body, {"Cookie": self.cookie, **(headers or {})})
        self.connection.request = authenticated_request

    def tearDown(self):
        self.connection.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def test_page_and_offline_chat(self):
        self.connection.request("GET", "/")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn(b"Personal Dev Agent", response.read())
        self.connection.request("POST", "/api/chat", json.dumps({"message": "hello"}), {"Content-Type": "application/json"})
        response = self.connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("offline mock", json.loads(response.read())["reply"])

    def test_cross_origin_request_is_rejected(self):
        self.connection.request("POST", "/api/chat", '{"message":"hello"}', {"Content-Type": "application/json", "Origin": "https://example.com"})
        response = self.connection.getresponse()
        self.assertEqual(response.status, 403)
        response.read()

    def test_invalid_message_is_rejected(self):
        self.connection.request("POST", "/api/chat", '{"message":42}', {"Content-Type": "application/json"})
        response = self.connection.getresponse()
        self.assertEqual(response.status, 400)
        response.read()

    def test_unknown_assets_do_not_expose_files(self):
        self.connection.request("GET", "/../.env")
        response = self.connection.getresponse()
        self.assertEqual(response.status, 404)
        response.read()

    def test_config_error_does_not_expose_supplied_value(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "secret-provider-value"}, clear=True):
            self.connection.request("POST", "/api/chat", '{"message":"hello"}',
                                    {"Content-Type": "application/json"})
            response = self.connection.getresponse()
            self.assertEqual(response.status, 503)
            self.assertNotIn("secret-provider-value", response.read().decode())
