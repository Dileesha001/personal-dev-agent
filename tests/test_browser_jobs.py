"""Offline browser lifecycle checks with real SQLite and controller cancellation."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.state import StateConflict, StateError
from personal_dev_agent.state.store import StateStore
from personal_dev_agent.web.api import Router
from personal_dev_agent.web.auth import OwnerAuth


class BrowserJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = AgentService(Settings(workspace=Path(self.temp.name)))
        self.auth = OwnerAuth('browser-test-secret-' * 3)
        self.cookie = 'agent_session=' + self.auth.login('browser-test-secret-' * 3)
        self.router = Router(origin='https://agent.example', auth=self.auth, service=self.service)

    def tearDown(self):
        self.router.close()
        deadline = time.monotonic() + 5
        while self.router.browser_jobs._active and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.router.browser_jobs._active)
        self.temp.cleanup()

    def request(self, method, path, payload=None, *, cookie=True, origin='https://agent.example'):
        body = b'' if payload is None else json.dumps(payload).encode()
        headers = [('host', 'agent.example'), ('origin', origin), ('content-type', 'application/json')]
        if cookie:
            headers.append(('cookie', self.cookie))
        try:
            request = self.router.prepare(method, path, headers, scheme='https')
            response = self.router.handle(request, body)
        except Exception as failure:
            if not hasattr(failure, 'response'):
                raise
            response = failure.response
        return response.status, json.loads(response.body)

    def wait_terminal(self, job_id):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            job = self.service.store.get_job(job_id)
            if job['status'] not in {'queued', 'running'}:
                return job
            time.sleep(.01)
        self.fail('Browser job did not stop')

    def test_saved_submission_retry_and_lookup_do_not_dispatch_twice(self):
        payload = {'message': 'hello', 'request_id': 'stable-browser'}
        with patch.object(self.service, 'run_browser_job', wraps=self.service.run_browser_job) as run:
            status, first = self.request('POST', '/api/jobs', payload)
            self.assertIn(status, {200, 202})
            status, retry = self.request('POST', '/api/jobs', payload)
            self.assertIn(status, {200, 202})
            self.assertEqual(first['job_id'], retry['job_id'])
            final = self.wait_terminal(first['job_id'])
            self.assertEqual(final['status'], 'completed')
            self.assertEqual(run.call_count, 1)
        status, lookup = self.request('GET', '/api/requests/stable-browser')
        self.assertEqual((status, lookup['id']), (200, first['job_id']))
        self.assertEqual(self.request('POST', '/api/jobs', {'message': 'changed', 'request_id': 'stable-browser'})[0], 409)
        self.assertEqual(len(self.service.store.history()), 1)

    def test_capacity_rejection_creates_no_job_and_retry_existing_still_works(self):
        started, release = threading.Event(), threading.Event()
        original = self.service.run_browser_job
        def waiting(*args, **kwargs):
            started.set()
            release.wait(3)
            return original(*args, **kwargs)
        try:
            with patch.object(self.service, 'run_browser_job', side_effect=waiting):
                payload = {'message': 'one', 'request_id': 'first'}
                _, first = self.request('POST', '/api/jobs', payload)
                self.assertTrue(started.wait(2))
                self.assertEqual(self.request('POST', '/api/jobs', {'message': 'two', 'request_id': 'second'})[0], 429)
                self.assertIsNone(self.service.store.find_request('second'))
                self.assertEqual(self.request('POST', '/api/jobs', payload)[1]['job_id'], first['job_id'])
                self.assertEqual(self.request('POST', '/api/chat', {'message': 'sync'})[0], 429)
        finally:
            release.set()
        self.wait_terminal(first['job_id'])

    def test_cancel_queued_job_is_durable_and_never_claimed(self):
        started, release = threading.Event(), threading.Event()
        original = self.service.run_browser_job
        def waiting(*args, **kwargs):
            started.set()
            release.wait(3)
            return original(*args, **kwargs)
        try:
            with patch.object(self.service, 'run_browser_job', side_effect=waiting):
                _, first = self.request('POST', '/api/jobs', {'message': 'cancel', 'request_id': 'cancel-queued'})
                self.assertTrue(started.wait(2))
                status, cancelled = self.request('POST', f"/api/jobs/{first['job_id']}/cancel")
                self.assertEqual((status, cancelled['status']), (200, 'cancelled'))
                self.assertTrue(cancelled['snapshot']['cancellation_requested'])
        finally:
            release.set()
        self.assertEqual(self.wait_terminal(first['job_id'])['status'], 'cancelled')
        with self.service.store._connection(write=False) as db:
            self.assertIsNone(db.execute('SELECT run_id FROM jobs WHERE id=?', (first['job_id'],)).fetchone()[0])
        reopened = StateStore(self.service.settings.state_path)
        self.assertTrue(reopened.get_job(first['job_id'])['snapshot']['cancellation_requested'])

    def test_running_cancellation_signals_loop_and_survives_final_checkpoint(self):
        started = threading.Event()
        original = self.service._execute
        def waiting(job, message, *, cancel, **kwargs):
            # Claim a real job, then check the same event used by the controller.
            from personal_dev_agent.agent.loop import JobResult
            from personal_dev_agent.adapters.models.contract import Message
            from dataclasses import asdict
            run_id = self.service.store.claim(job['id'], lease_seconds=30)
            started.set()
            if not cancel.wait(3):
                raise RuntimeError('Cancellation was not delivered')
            self.service.store.checkpoint(job['id'], run_id, asdict(JobResult('cancelled', (Message('user', message),))))
            return self.service.store.get_job(job['id'])
        with patch.object(self.service, '_execute', side_effect=waiting):
            _, first = self.request('POST', '/api/jobs', {'message': 'cancel running', 'request_id': 'cancel-running'})
            self.assertTrue(started.wait(2))
            status, _ = self.request('POST', f"/api/jobs/{first['job_id']}/cancel")
            self.assertIn(status, {200, 202})
            final = self.wait_terminal(first['job_id'])
        self.assertEqual(final['status'], 'cancelled')
        self.assertTrue(final['snapshot']['cancellation_requested'])
        self.assertEqual(self.request('POST', f"/api/jobs/{first['job_id']}/cancel")[1]['status'], 'cancelled')

    def test_cancel_and_lookup_owner_origin_and_session_boundaries(self):
        foreign = StateStore(self.service.settings.state_path, owner_id='someone-else')
        job, _ = foreign.create_job('private', scope={}, request_id='foreign-request')
        path = f"/api/jobs/{job['id']}/cancel"
        self.assertEqual(self.request('POST', path)[0], 404)
        self.assertEqual(self.request('GET', '/api/requests/foreign-request')[0], 404)
        self.assertEqual(self.request('POST', path, cookie=False)[0], 401)
        self.assertEqual(self.request('POST', path, origin='https://evil.example')[0], 403)
        self.assertEqual(self.request('POST', '/api/jobs', {'message': 'missing key'})[0], 400)
        self.assertEqual(self.request('POST', '/api/jobs', {'message': 'bad', 'request_id': 'x', 'provider': 'live'})[0], 400)

    def test_restart_recovery_never_replays_and_deleted_request_remains_spent(self):
        job, _ = self.service.queue_browser_job('orphan', request_id='orphan-request')
        with self.service.store._connection() as db:
            db.execute("UPDATE jobs SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job['id'],))
        status, record = self.request('GET', '/api/requests/orphan-request')
        self.assertEqual((status, record['status']), (200, 'interrupted'))
        self.assertEqual(self.request('POST', '/api/jobs', {'message': 'orphan', 'request_id': 'orphan-request'})[1]['job_id'], job['id'])
        self.service.store.delete_conversation(job['conversation_id'])
        self.assertEqual(self.request('POST', '/api/jobs', {'message': 'orphan', 'request_id': 'orphan-request'})[0], 409)

    def test_expired_running_lease_is_recovered_by_read_without_reexecution(self):
        job, _ = self.service.queue_browser_job('crashed', request_id='crashed-request')
        self.service.store.claim(job['id'], lease_seconds=30)
        with self.service.store._connection() as db:
            db.execute("UPDATE jobs SET lease_until='2000-01-01T00:00:00+00:00' WHERE id=?", (job['id'],))
        status, record = self.request('GET', '/api/jobs/' + job['id'])
        self.assertEqual((status, record['status']), (200, 'interrupted'))
        self.assertFalse(self.router.browser_jobs._active)

    def test_controller_failure_is_terminal_and_completed_cancel_is_noop(self):
        with patch.object(self.service, 'run_browser_job', side_effect=RuntimeError('secret-runtime-path')):
            _, record = self.request('POST', '/api/jobs', {'message': 'failure', 'request_id': 'fail'})
            final = self.wait_terminal(record['job_id'])
        self.assertEqual(final['status'], 'interrupted')
        self.assertNotIn('secret-runtime-path', json.dumps(final))
        _, record = self.request('POST', '/api/jobs', {'message': 'complete', 'request_id': 'complete'})
        self.assertEqual(self.wait_terminal(record['job_id'])['status'], 'completed')
        self.assertEqual(self.request('POST', f"/api/jobs/{record['job_id']}/cancel")[1]['status'], 'completed')
