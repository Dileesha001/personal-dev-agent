import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from personal_dev_agent.web.api import Router, RequestError
from personal_dev_agent.web.auth import OwnerAuth
from tests import test_hosted_model_jobs as job_tests


class LiveApiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = job_tests.HostedModelJobTests()
        self.fixture.setUp()
        self.auth = OwnerAuth('test-secret-' * 4, owner_id='owner')
        self.cookie = 'agent_session=' + self.auth.login('test-secret-' * 4)
        self.service = SimpleNamespace(settings=SimpleNamespace(max_concurrent_jobs=1),
                                       store=SimpleNamespace(owner_id=self.auth.owner_id))
        self.router = Router(origin='https://agent.example', auth=self.auth, service=self.service,
            browser_jobs=Mock(), live_jobs=self.fixture.service)

    def call(self, method, path, payload=None, *, authenticated=True):
        body = b'' if payload is None else json.dumps(payload).encode()
        headers = [('host', 'agent.example'), ('origin', 'https://agent.example')]
        if authenticated:
            headers.append(('cookie', self.cookie))
        if payload is not None:
            headers.extend([('content-type', 'application/json'), ('content-length', str(len(body)))])
        try:
            request = self.router.prepare(method, path, headers, scheme='https')
            response = self.router.handle(request, body)
        except RequestError as failure:
            response = failure.response
        return response.status, json.loads(response.body)

    def test_unauthenticated_submission_never_reserves_or_queues(self):
        status, _ = self.call('POST', '/api/live/jobs', {'message': 'hello', 'request_id': 'stable'}, authenticated=False)
        self.assertEqual(status, 401)
        self.assertEqual(set(self.fixture.fixture.records.items), {'control'})

    def test_persisted_job_can_be_read_by_job_and_request_after_completion(self):
        status, job = self.call('POST', '/api/live/jobs', {'message': 'hello', 'request_id': 'stable'})
        self.assertEqual(status, 202)
        self.fixture.service.run(self.fixture.reference())
        status, result = self.call('GET', '/api/live/jobs/' + job['id'])
        self.assertEqual((status, result['status']), (200, 'completed'))
        _, repeated = self.call('GET', '/api/live/requests/stable')
        self.assertEqual(result, repeated)
        self.fixture.model.respond.assert_called_once()

    def test_browser_cannot_supply_model_role_funding_or_quota(self):
        for field in ('model', 'role_arn', 'funding', 'limits', 'owner'):
            with self.subTest(field=field):
                status, _ = self.call('POST', '/api/live/jobs',
                    {'message': 'hello', 'request_id': 'stable', field: 'override'})
                self.assertEqual(status, 400)
        self.fixture.model.respond.assert_not_called()

    def test_disabled_hosted_admission_still_allows_saved_reads_and_cancellation(self):
        _, job = self.call('POST', '/api/live/jobs', {'message': 'hello', 'request_id': 'stable'})
        self.service.admission = lambda: False
        self.assertEqual(self.call('POST', '/api/live/jobs', {'message': 'more', 'request_id': 'next'})[0], 503)
        self.assertEqual(self.call('GET', '/api/live/jobs/' + job['id'])[0], 200)
        status, cancelled = self.call('POST', '/api/live/jobs/' + job['id'] + '/cancel')
        self.assertEqual((status, cancelled['status']), (200, 'cancelled'))

    def test_missing_live_runtime_does_not_switch_mock_default(self):
        self.router.live_jobs = None
        self.assertEqual(self.call('POST', '/api/live/jobs', {'message': 'hello', 'request_id': 'stable'})[0], 503)
