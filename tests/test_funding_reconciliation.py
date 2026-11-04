"""Check the financial reconciliation and fail-closed evidence boundaries."""
import copy
import json
from pathlib import Path
import unittest

from deployment.reconcile_funding import reconcile


class FundingReconciliationTests(unittest.TestCase):
    def setUp(self):
        directory = Path(__file__).resolve().parents[1] / 'docs' / 'evidence'
        names = ['t39-followup-observations.json', 't39-cost-explorer.json', 't39-cost-model.json',
                 't35-model-usage.json', 't39-owner-approval.json', 't39-billing-query-approval.json']
        self.inputs = [json.loads((directory / name).read_text(encoding='utf-8')) for name in names]

    def test_report_reconciles_known_model_usage_without_releasing_unknown_call(self):
        report = reconcile(*self.inputs)
        self.assertEqual(report['funding_gate'], 'GO_BOUNDED_FREE_PLAN_PILOT')
        self.assertEqual(report['bedrock_reported_tokens_matched'], {'input': '6087.000', 'output': '1009.000'})
        self.assertEqual(report['query_fee_reserved_usd'], '0.03')
        self.assertFalse(report['t35_unknown_call_reservation_released'])
        self.assertFalse(report['final_invoice_reconciled'])
        self.assertFalse(report['individual_promotional_grant_terms_verified'])
        self.assertEqual([p['net_at_currency_precision_usd'] for p in report['monthly_account_costs']], ['0.00', '0.00'])

    def test_foreign_account_or_paid_plan_or_expired_evidence_cannot_pass(self):
        for field, value in [('accountId', '000000000000'), ('accountPlanType', 'PAID'),
                             ('accountPlanExpirationDate', '2020-01-01T00:00:00+00:00')]:
            with self.subTest(field=field):
                args = copy.deepcopy(self.inputs)
                args[0]['plan'][field] = value
                with self.assertRaises(AssertionError):
                    reconcile(*args)

    def test_query_scope_and_fee_approval_cannot_be_widened(self):
        for mutation in ('scope', 'fee', 'count'):
            with self.subTest(mutation=mutation):
                args = copy.deepcopy(self.inputs)
                if mutation == 'scope':
                    args[1]['request']['Filter']['Dimensions']['Values'] = ['000000000000']
                elif mutation == 'fee':
                    args[5]['max_query_fee_usd'] = '0.40'
                else:
                    args[1]['requests_attempted'] = 5
                with self.assertRaises(AssertionError):
                    reconcile(*args)

    def test_positive_net_charge_or_truncated_data_cannot_pass(self):
        for mutation in ('charge', 'truncated'):
            with self.subTest(mutation=mutation):
                args = copy.deepcopy(self.inputs)
                response = args[1]['additional_reads'][0]['response']
                if mutation == 'charge':
                    response['ResultsByTime'][0]['Groups'][0]['Metrics']['UnblendedCost']['Amount'] = '1'
                else:
                    response['NextPageToken'] = 'incomplete'
                with self.assertRaises(AssertionError):
                    reconcile(*args)

    def test_usage_mismatch_or_insufficient_reservation_cannot_pass(self):
        for field, value in [('reported_input_tokens', 1), ('reserved_or_measured_usd', 0)]:
            with self.subTest(field=field):
                args = copy.deepcopy(self.inputs)
                args[3][field] = value
                with self.assertRaises(AssertionError):
                    reconcile(*args)
