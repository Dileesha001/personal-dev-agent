"""Authenticated, exact-plan browser approval boundaries."""
import unittest
from dataclasses import replace
from datetime import timedelta
from tests import test_api as api_fixture
from personal_dev_agent.adapters.models.responses import FakeResponsesModel
from personal_dev_agent.state import StateStore
from personal_dev_agent.state.store import _now, _stamp


class ActionReviewTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, *args, **kwargs):
        status, headers, data = api_fixture.ApiTests.response(self, await api_fixture.ApiTests.call(self, *args, **kwargs))
        return status, data, headers
    asyncTearDown = api_fixture.ApiTests.asyncTearDown
    async def asyncSetUp(self):
        await api_fixture.ApiTests.asyncSetUp(self)
        self.app.settings = replace(self.app.settings, request_timeout=8)
        self.service.settings = replace(self.settings, repositories=frozenset({'owner/sandbox'}))
        self.job = self.service.submit('Create draft PR owner/sandbox', provider=FakeResponsesModel(), operations=('create_draft_pr',))
        self.approval = self.job['approvals'][0]['id']
        self.path = '/api/approvals/' + self.approval
        self.review = self.service.store.review_approval(self.approval)
        self.binding = {'digest': self.review['plan_digest'], 'version': self.review['plan_version']}

    async def test_review_is_owner_only_and_exact(self):
        status, data, _ = await self.call(path=self.path)
        self.assertEqual(status, 200)
        self.assertEqual(data['plan'], self.review['plan'])
        self.assertIn('SIMULATION ONLY', data['effects'])
        self.assertEqual((await self.call(path=self.path, authenticated=False))[0], 401)
        self.assertEqual((await self.call(path='/api/approvals/' + 'a'*32))[0], 404)
        self.service.store = StateStore(self.settings.state_path, owner_id='other')
        self.assertEqual((await self.call(path=self.path))[0], 401)

    async def test_decision_dispatch_and_replay(self):
        payload = dict(self.binding, decision='approved')
        self.assertEqual((await self.call('POST', self.path+'/decision', payload))[0], 200)
        self.assertEqual(self.service.store.get_job(self.job['id'])['tools'][0]['state'], 'denied')
        status, data, _ = await self.call('POST', self.path+'/resume', self.binding)
        self.assertEqual(status, 200)
        self.assertFalse(data['report']['real_work_verified'])
        self.assertEqual((await self.call('POST', self.path+'/resume', self.binding))[0], 409)

    async def test_rejection_and_invalid_payloads(self):
        for payload in [dict(self.binding, decision=[]), dict(self.binding, decision='merge'),
                        dict(self.binding, decision='approved', arguments={})]:
            self.assertEqual((await self.call('POST', self.path+'/decision', payload))[0], 400)
        payload = dict(self.binding, decision='approved', digest='0'*64)
        self.assertEqual((await self.call('POST', self.path+'/decision', payload))[0], 409)
        self.assertEqual((await self.call('POST', self.path+'/decision', dict(self.binding, decision='rejected')))[0], 200)
        self.assertEqual((await self.call('POST', self.path+'/resume', self.binding))[0], 409)

    async def test_expiry_and_revocation(self):
        self.assertEqual((await self.call('POST', self.path+'/decision', dict(self.binding, decision='approved')))[0], 200)
        self.assertEqual((await self.call('POST', self.path+'/decision', dict(self.binding, decision='revoked')))[0], 200)
        self.assertEqual((await self.call('POST', self.path+'/resume', self.binding))[0], 409)

    async def test_expired_approval_cannot_be_decided(self):
        with self.service.store._connection() as db:
            db.execute('UPDATE approvals SET expires_at=? WHERE id=?', (_stamp(_now()-timedelta(seconds=1)), self.approval))
        self.assertEqual((await self.call('POST', self.path+'/decision', dict(self.binding, decision='approved')))[0], 409)
