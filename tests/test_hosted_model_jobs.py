import copy
import json
import unittest
from unittest.mock import Mock

from personal_dev_agent.adapters.models.contract import FinalAnswer, ModelResponse, ProviderError, TokenUsage
from personal_dev_agent.live.hosted_jobs import HostedModelJobs
from personal_dev_agent.live.limits import LimitError
from tests import test_cloud_usage as usage_tests


class HostedModelJobTests(unittest.TestCase):
    def setUp(self):
        fixture = usage_tests.CloudUsageTests()
        fixture.setUp()
        self.fixture = fixture
        self.model = Mock()
        self.model.respond.return_value = ModelResponse('completed', TokenUsage(10, 5, 'reported'),
                                                       'live', FinalAnswer('An advisory answer.'))
        self.send = Mock()
        self.service = HostedModelJobs(fixture.ledger, owner='owner', admitted=lambda: True,
                                       model=self.model, send=self.send)

    def submit(self):
        return self.service.submit('Explain this task.', request_id='stable-request')

    def reference(self):
        return self.send.call_args.args[0]

    def test_intent_outbox_result_and_usage_survive_reopen(self):
        job = self.submit()
        self.assertEqual(job['status'], 'queued')
        self.assertIsNotNone(self.fixture.records.get('outbox#' + job['id']))
        result = self.service.run(self.reference())
        self.assertEqual(result['status'], 'completed')
        self.assertGreater(result['usage']['reserved_or_measured_units'], 0)
        reopened = HostedModelJobs(self.fixture.ledger, owner='owner')
        self.assertEqual(reopened.find('stable-request'), result)
        self.assertEqual(result['snapshot']['messages'][-1]['content'], 'An advisory answer.')

    def test_retry_or_duplicate_delivery_never_repeats_model(self):
        job = self.submit()
        self.assertEqual(self.submit()['id'], job['id'])
        self.service.run(self.reference())
        first = self.service.get(job['id'])
        self.assertEqual(self.service.run(self.reference()), first)
        self.assertEqual(self.submit(), first)
        self.model.respond.assert_called_once()

    def test_send_acknowledgement_loss_retains_repairable_outbox(self):
        self.send.side_effect = LimitError('delivery_uncertain')
        with self.assertRaises(LimitError):
            self.submit()
        job = self.service.find('stable-request')
        self.assertIsNotNone(self.fixture.records.get('outbox#' + job['id']))
        self.send.side_effect = None
        self.service.deliver(job['id'])
        self.service.run(self.reference())
        self.model.respond.assert_called_once()

    def test_default_disabled_and_foreign_owner_cannot_read(self):
        disabled = HostedModelJobs(self.fixture.ledger, owner='owner')
        with self.assertRaisesRegex(LimitError, 'live_disabled'):
            disabled.submit('message', request_id='new')
        job = self.submit()
        foreign = HostedModelJobs(self.fixture.ledger, owner='different')
        with self.assertRaisesRegex(LimitError, 'job_unavailable'):
            foreign.get(job['id'])

    def test_input_binding_and_reference_shape_cannot_expand_scope(self):
        self.submit()
        with self.assertRaisesRegex(LimitError, 'request_binding_mismatch'):
            self.service.submit('different input', request_id='stable-request')
        for reference in ({**self.reference(), 'role': 'admin'},
                          {**self.reference(), 'sequence': True}):
            with self.assertRaisesRegex(LimitError, 'invalid_job_reference'):
                self.service.run(reference)
        self.model.respond.assert_not_called()

    def test_cancellation_before_and_during_inference_is_persisted(self):
        job = self.submit()
        self.service.cancel(job['id'])
        self.assertEqual(self.service.run(self.reference())['status'], 'cancelled')
        self.model.respond.assert_not_called()
        self.setUp()
        job = self.submit()
        response = self.model.respond.return_value
        def answer(request):
            self.service.cancel(job['id'])
            return response
        self.model.respond.side_effect = answer
        result = self.service.run(self.reference())
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(result['snapshot']['messages']), 1)
        self.assertGreater(result['usage']['reserved_or_measured_microusd'], 0)

    def test_unknown_remote_outcome_cannot_be_replayed_or_free_slot(self):
        job = self.submit()
        self.model.respond.side_effect = ProviderError('timeout')
        result = self.service.run(self.reference())
        self.assertEqual(result['status'], 'interrupted')
        self.service.run(self.reference())
        self.model.respond.assert_called_once()
        self.assertEqual(self.fixture.records.get('control')['active'], job['id'])

    def test_missing_usage_response_keeps_reservation_and_can_complete(self):
        self.model.respond.return_value = ModelResponse('completed', TokenUsage(), 'live', FinalAnswer('Answer.'))
        self.submit()
        result = self.service.run(self.reference())
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['usage']['source'], 'conservative_reservation')

    def test_expired_initial_claim_cancels_without_model_call(self):
        self.submit()
        self.fixture.now += 61
        result = self.service.run(self.reference())
        self.assertEqual(result['status'], 'cancelled')
        self.model.respond.assert_not_called()
