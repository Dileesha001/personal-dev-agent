"""Distributed-accounting invariants; no real AWS or model calls."""
import copy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import threading
import unittest

from personal_dev_agent.adapters.models.bedrock import encode_request
from personal_dev_agent.adapters.models.contract import (FinalAnswer, Message,
    ModelRequest, ModelResponse, TokenUsage)
from personal_dev_agent.live.cloud_usage import CloudUsageLedger, DynamoRecords
from personal_dev_agent.live.limits import LiveLimits, LimitError, payload_digest


class AtomicMemoryRecords:
    """Serializable test authority shared by otherwise independent controllers."""
    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()
        self.after_commit = None

    def get(self, key):
        with self.lock:
            return copy.deepcopy(self.items.get(key))

    def commit(self, changes):
        with self.lock:
            for key, (old, _) in changes.items():
                actual = self.items.get(key)
                if (None if actual is None else actual['revision']) != (None if old is None else old['revision']):
                    raise LimitError('authority_conflict')
            for key, (old, new) in changes.items():
                self.items[key] = {**copy.deepcopy(new), 'revision': 1 if old is None else old['revision'] + 1}
        if self.after_commit is not None:
            self.after_commit()


class CloudUsageTests(unittest.TestCase):
    def setUp(self):
        self.now = 1793707200
        self.records = AtomicMemoryRecords()
        self.ledger = CloudUsageLedger(self.records, clock=lambda: self.now)
        self.request = ModelRequest((Message('user', 'Explain the saved job.'),), (), 128, 30)
        from personal_dev_agent.adapters.models.bedrock import ACCOUNT_ID, REGION, MODEL_ID
        self.funding = dict(account_id=ACCOUNT_ID, region=REGION, model_id=MODEL_ID,
            plan='FREE', status='ACTIVE', model_available=True, credit_coverage_confirmed=True,
            remaining_usd=10, observed_at=self.now, expires_at=self.now + 10000)
        self.ledger.authorize(self.funding)

    def start(self, key='owner:request'):
        return self.ledger.start_job(key, request_digest=payload_digest(encode_request(self.request)))

    def response(self, usage=TokenUsage(30, 10, 'reported')):
        return ModelResponse('completed', usage, 'live', FinalAnswer('Advisory response.'))

    def test_independent_controllers_share_one_active_slot(self):
        barrier = threading.Barrier(8)
        def run(index):
            controller = CloudUsageLedger(self.records, clock=lambda: self.now)
            barrier.wait()
            try:
                return controller.start_job(str(index), request_digest='a' * 64)
            except LimitError:
                return None
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run, range(8)))
        self.assertEqual(sum(item is not None for item in results), 1)

    def test_request_tombstone_survives_close_and_reauthorization(self):
        job = self.start()
        self.ledger.finish_job(job)
        self.ledger.authorize(self.funding)
        with self.assertRaisesRegex(LimitError, 'request_already_started'):
            self.start()
        with self.assertRaisesRegex(LimitError, 'request_binding_mismatch'):
            self.ledger.start_job('owner:request', request_digest='b' * 64)

    def test_dispatch_is_single_use_across_restart_and_binds_payload(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        with self.assertRaisesRegex(LimitError, 'dispatch_denied'):
            self.ledger.dispatch(job, call, {'modelId': 'different'})
        restarted = CloudUsageLedger(self.records, clock=lambda: self.now)
        restarted.dispatch(job, call, encode_request(self.request))
        with self.assertRaisesRegex(LimitError, 'dispatch_denied'):
            restarted.dispatch(job, call, encode_request(self.request))

    def test_lost_dispatch_acknowledgement_never_allows_second_dispatch(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        def lost_ack():
            raise LimitError('authority_unavailable')
        self.records.after_commit = lost_ack
        with self.assertRaisesRegex(LimitError, 'authority_unavailable'):
            self.ledger.dispatch(job, call, encode_request(self.request))
        self.records.after_commit = None
        with self.assertRaisesRegex(LimitError, 'dispatch_denied'):
            self.ledger.dispatch(job, call, encode_request(self.request))

    def test_timeout_keeps_charge_and_slot_after_expiry_and_restart(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        self.ledger.dispatch(job, call, encode_request(self.request))
        before = copy.deepcopy(self.records.items)
        self.ledger.settle(call, error_code='timeout')
        self.now += 1000
        restarted = CloudUsageLedger(self.records, clock=lambda: self.now)
        self.assertEqual(self.records.get('control')['active'], job)
        with self.assertRaisesRegex(LimitError, 'call_unresolved'):
            restarted.finish_job(job)
        with self.assertRaisesRegex(LimitError, 'jobs_active'):
            restarted.authorize({**self.funding, 'observed_at': self.now})
        self.assertEqual(self.records.get('job#' + job)['tokens'], before['job#' + job]['tokens'])

    def test_cancel_and_disable_before_dispatch_deny_and_preserve_reservation(self):
        for action in ('cancel', 'disable'):
            with self.subTest(action=action):
                self.setUp()
                job = self.start()
                call = self.ledger.reserve(job, self.request)
                self.ledger.cancel(job) if action == 'cancel' else self.ledger.disable()
                with self.assertRaises(LimitError):
                    self.ledger.dispatch(job, call, encode_request(self.request))
                self.ledger.settle(call, error_code='disabled')
                self.ledger.finish_job(job)
                self.assertGreater(self.records.get('job#' + job)['tokens'], 0)
                self.assertEqual(self.records.get('call#' + call)['state'], 'aborted')

    def test_disable_racing_with_dispatch_is_caught_by_transaction_revision(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        original = self.records.commit
        def racing(changes):
            self.records.commit = original
            self.ledger.disable()
            return original(changes)
        self.records.commit = racing
        with self.assertRaisesRegex(LimitError, 'authority_conflict'):
            self.ledger.dispatch(job, call, encode_request(self.request))
        self.assertEqual(self.records.get('call#' + call)['state'], 'reserved')

    def test_missing_usage_retains_conservative_reservation(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        self.ledger.dispatch(job, call, encode_request(self.request))
        reserved = self.records.get('call#' + call)['tokens']
        self.ledger.settle(call, self.response(TokenUsage()))
        self.assertEqual(self.records.get('call#' + call)['tokens'], reserved)
        self.assertEqual(self.records.get('call#' + call)['usage_source'], 'conservative_reservation')
        self.ledger.finish_job(job)

    def test_reported_usage_cannot_refund_and_overrun_disables_admission(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        self.ledger.dispatch(job, call, encode_request(self.request))
        self.ledger.settle(call, self.response(TokenUsage(200000, 1000, 'reported')))
        self.assertFalse(self.records.get('control')['enabled'])
        self.assertEqual(self.records.get('job#' + job)['tokens'], 201000)
        self.assertEqual(self.records.get('call#' + call)['tokens'], 201000)

    def test_stale_funding_and_deadlines_deny_dispatch(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        self.now += 901
        with self.assertRaises(LimitError):
            self.ledger.dispatch(job, call, encode_request(self.request))
        self.assertEqual(self.records.get('call#' + call)['state'], 'reserved')

    def test_daily_usage_survives_reauthorization_and_window_survives_midnight(self):
        from datetime import datetime, timezone
        self.now = int(datetime(2026, 11, 4, 23, 59, 50, tzinfo=timezone.utc).timestamp())
        funding = {**self.funding, 'observed_at': self.now, 'expires_at': self.now + 10000}
        self.ledger.authorize(funding, replace(LiveLimits(), daily_microusd=1000))
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        self.ledger.dispatch(job, call, encode_request(self.request))
        self.ledger.settle(call, self.response())
        self.now += 20
        with self.assertRaisesRegex(LimitError, 'cost_limit'):
            self.ledger.reserve(job, self.request)
        self.ledger.finish_job(job)
        self.ledger.authorize({**funding, 'observed_at': self.now}, replace(LiveLimits(), daily_tokens=32768))
        job = self.start('new request')
        for _ in range(6):
            try:
                call = self.ledger.reserve(job, self.request)
            except LimitError:
                break
            self.ledger.dispatch(job, call, encode_request(self.request))
            self.ledger.settle(call, self.response())
        self.assertGreater(len([key for key in self.records.items if key.startswith('day#')]), 1)

    def test_daily_counter_does_not_reset_when_authorization_generation_changes(self):
        from personal_dev_agent.live.limits import reserve_tokens
        units = reserve_tokens(encode_request(self.request)) + self.request.max_output_tokens
        limits = replace(LiveLimits(), job_tokens=units * 2, daily_tokens=units * 2)
        self.ledger.authorize(self.funding, limits)
        for index in range(2):
            job = self.start(str(index))
            call = self.ledger.reserve(job, self.request)
            self.ledger.dispatch(job, call, encode_request(self.request))
            self.ledger.settle(call, self.response())
            self.ledger.finish_job(job)
            self.ledger.authorize(self.funding, limits)
        job = self.start('third')
        with self.assertRaisesRegex(LimitError, 'daily_token_limit'):
            self.ledger.reserve(job, self.request)

    def test_known_small_usage_does_not_refund_conservative_charge(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        self.ledger.dispatch(job, call, encode_request(self.request))
        before = self.records.get('call#' + call)['cost']
        self.ledger.settle(call, self.response())
        self.assertEqual(self.records.get('call#' + call)['cost'], before)
        with self.assertRaisesRegex(LimitError, 'call_already_settled'):
            self.ledger.settle(call, self.response())

    def test_existing_limited_model_consumes_shared_permit(self):
        from personal_dev_agent.live.limits import LimitedModel
        from unittest.mock import Mock
        job = self.start()
        model = Mock()
        model.respond.return_value = self.response()
        response = LimitedModel(self.ledger, job, model=model).respond(self.request)
        self.assertEqual(response.answer.text, 'Advisory response.')
        model.respond.assert_called_once()
        self.ledger.finish_job(job)

    def test_cancel_after_dispatch_does_not_release_slot_until_response_is_settled(self):
        job = self.start()
        call = self.ledger.reserve(job, self.request)
        self.ledger.dispatch(job, call, encode_request(self.request))
        self.ledger.cancel(job)
        with self.assertRaisesRegex(LimitError, 'call_unresolved'):
            self.ledger.finish_job(job)
        self.ledger.settle(call, self.response())
        self.ledger.finish_job(job)
        self.assertEqual(self.records.get('job#' + job)['state'], 'cancelled')

    def test_baseline_limits_cannot_be_loosened(self):
        with self.assertRaisesRegex(LimitError, 'invalid_limits'):
            self.ledger.authorize(self.funding, replace(LiveLimits(), concurrent_jobs=2))

    def test_dynamodb_wire_uses_strong_reads_and_revision_conditions(self):
        import boto3
        from botocore.stub import Stubber
        client = boto3.client('dynamodb', region_name='ap-southeast-2',
            aws_access_key_id='test', aws_secret_access_key='test')
        records = DynamoRecords(client, 'test-authority')
        with Stubber(client) as stub:
            stub.add_response('get_item', {}, {'TableName': 'test-authority',
                'Key': {'pk': {'S': 'live#v1'}, 'sk': {'S': 'control'}}, 'ConsistentRead': True})
            self.assertIsNone(records.get('control'))
            stub.add_response('transact_write_items', {}, {'TransactItems': [{'Put': {
                'TableName': 'test-authority',
                'Item': {'enabled': {'BOOL': False}, 'pk': {'S': 'live#v1'},
                         'sk': {'S': 'control'}, 'revision': {'N': '3'}},
                'ConditionExpression': '#rev = :rev', 'ExpressionAttributeNames': {'#rev': 'revision'},
                'ExpressionAttributeValues': {':rev': {'N': '2'}}}}]})
            records.commit({'control': ({'revision': 2}, {'enabled': False})})
            stub.assert_no_pending_responses()

    def test_runtime_factory_pins_frozen_temporary_credentials_and_endpoints(self):
        from unittest.mock import Mock
        from personal_dev_agent.live.cloud_usage import runtime_records
        session = Mock()
        frozen = Mock(access_key='temporary', secret_key='private', token='session')
        session.get_credentials.return_value.get_frozen_credentials.return_value = frozen
        session.client.return_value.get_caller_identity.return_value = {'Account': '145305170734'}
        runtime_records(session, 'authority')
        self.assertEqual(session.client.call_count, 2)
        for call in session.client.call_args_list:
            self.assertEqual(call.kwargs['aws_session_token'], 'session')
            self.assertEqual(call.kwargs['config'].retries['total_max_attempts'], 1)
            self.assertEqual(call.kwargs['endpoint_url'],
                'https://' + call.args[0] + '.ap-southeast-2.amazonaws.com')
        session.client.reset_mock()
        frozen.token = None
        with self.assertRaisesRegex(LimitError, 'authority_identity_mismatch'):
            runtime_records(session, 'authority')
        session.client.assert_not_called()

    def test_corrupt_or_missing_funding_denies_without_initializing_new_authority(self):
        for funding in ('null', '{}', 'bad json'):
            control = self.records.get('control')
            self.records.commit({'control': (control, {**control, 'funding_json': funding})})
            with self.assertRaisesRegex(LimitError, 'funding_unavailable'):
                self.start()
        self.assertEqual(set(self.records.items), {'control'})

    def test_sdk_unknown_outcome_is_fixed_error_and_not_retried(self):
        import boto3
        from botocore.stub import Stubber
        client = boto3.client('dynamodb', region_name='ap-southeast-2',
            aws_access_key_id='test', aws_secret_access_key='test')
        records = DynamoRecords(client, 'test-authority')
        with Stubber(client) as stub:
            stub.add_client_error('transact_write_items', service_error_code='InternalServerError',
                                  service_message='private-provider-message')
            with self.assertRaisesRegex(LimitError, '^authority_unavailable$'):
                records.commit({'control': (None, {'enabled': False})})
            stub.assert_no_pending_responses()
