import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler, serve
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.state.store import StateStore


class OwnerAuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = 100
        self.auth = OwnerAuth('a' * 48, clock=lambda: self.now, ttl=60)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.auth = self.auth
        settings = Settings(workspace=Path(self.temp.name))
        self.server.service = AgentService(settings)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, method, path, payload=None, **headers):
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        if self.cookie:
            headers.setdefault('Cookie', self.cookie)
        headers.setdefault('Content-Type', 'application/json')
        connection.request(method, path, None if payload is None else json.dumps(payload), headers)
        response = connection.getresponse()
        result = response.status, {name.lower(): value for name, value in response.getheaders()}, response.read()
        connection.close()
        return result

    def login(self):
        status, headers, _ = self.request('POST', '/api/login', {'secret': 'a' * 48})
        self.assertEqual(status, 200)
        cookie = headers['set-cookie']
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Strict', cookie)
        self.cookie = cookie.split(';')[0]

    def test_all_private_routes_fail_closed(self):
        for method, path in [('GET', '/api/conversations'), ('GET', '/api/jobs/unknown'),
                             ('GET', '/api/jobs/unknown/evidence/unknown'),
                             ('POST', '/api/chat'), ('DELETE', '/api/conversations/unknown'),
                             ('POST', '/api/approvals/unknown'), ('POST', '/api/connectors/github'),
                             ('GET', '/api/session')]:
            with self.subTest(path=path):
                self.assertEqual(self.request(method, path)[0], 401)
        self.assertEqual(self.request('GET', '/')[0], 200)
        self.server.auth = None
        self.assertEqual(self.request('GET', '/api/conversations')[0], 401)

    def test_login_logout_replay_and_expiry(self):
        self.assertEqual(self.request('POST', '/api/login', {'secret': 'bad'})[0], 401)
        self.login()
        self.assertEqual(self.request('GET', '/api/session')[0], 200)
        self.assertEqual(self.request('POST', '/api/logout')[0], 200)
        self.assertEqual(self.request('GET', '/api/session')[0], 401)
        self.login()
        self.now += 60
        self.assertEqual(self.request('POST', '/api/chat', {'message': 'private'})[0], 401)
        self.assertEqual(self.server.service.store.history(), [])

    def test_forgery_origin_and_restart(self):
        self.cookie = 'agent_session=' + 'x' * 43
        self.assertEqual(self.request('GET', '/api/session')[0], 401)
        self.assertEqual(self.request('POST', '/api/login', {'secret': 'a' * 48}, Origin='https://evil.example')[0], 403)
        self.login()
        self.assertEqual(self.request('POST', '/api/logout', Origin='null')[0], 403)
        self.assertEqual(self.request('GET', '/api/session')[0], 200)
        self.server.auth = OwnerAuth('a' * 48)
        self.assertEqual(self.request('GET', '/api/session')[0], 401)

    def test_foreign_records_and_owner_mismatch(self):
        foreign = StateStore(self.server.service.settings.state_path, owner_id='other-owner')
        job, _ = foreign.create_job('foreign secret', scope={})
        self.login()
        for method, path in [('GET', '/api/jobs/' + job['id']),
                             ('GET', '/api/conversations/' + job['conversation_id']),
                             ('DELETE', '/api/conversations/' + job['conversation_id'])]:
            self.assertEqual(self.request(method, path)[0], 404)
        self.assertEqual(json.loads(self.request('GET', '/api/conversations')[2]), [])
        self.server.auth.owner_id = 'other-owner'
        self.assertEqual(self.request('GET', '/api/conversations')[0], 401)

    def test_login_throttle_and_input_validation(self):
        for _ in range(5):
            self.assertEqual(self.request('POST', '/api/login', {'secret': 'bad'})[0], 401)
        self.assertEqual(self.request('POST', '/api/login', {'secret': 'a' * 48})[0], 401)
        self.now += 61
        self.login()
        self.assertEqual(self.request('POST', '/api/login', [1])[0], 400)
        with self.assertRaises(ValueError):
            OwnerAuth('short')

    def test_missing_secret_fails_before_server_or_state_creation(self):
        with patch.dict('os.environ', {}, clear=True), patch(
                'personal_dev_agent.web.server.ThreadingHTTPServer') as server, patch(
                'personal_dev_agent.web.server.AgentService') as service:
            with self.assertRaisesRegex(ValueError, 'AGENT_OWNER_SECRET'):
                serve(settings=self.server.service.settings)
            server.assert_not_called()
            service.assert_not_called()

    def test_sessions_are_independent_and_foreign_evidence_is_private(self):
        self.login()
        first = self.cookie
        self.login()
        self.assertNotEqual(first, self.cookie)
        self.assertEqual(self.request('POST', '/api/logout')[0], 200)
        self.cookie = first
        self.assertEqual(self.request('GET', '/api/session')[0], 200)
        foreign = StateStore(self.server.service.settings.state_path, owner_id='other-owner')
        job, _ = foreign.create_job('private', scope={})
        self.assertEqual(self.request('GET', '/api/jobs/' + job['id'] + '/evidence/unknown')[0], 404)
