"""Recompute T39's saved billing evidence; no AWS calls or control changes."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, ROUND_UP
import hashlib
import json
from pathlib import Path


ACCOUNT = '145305170734'
D = Decimal


def reconcile(observations, explorer, model, usage, allowance, approval):
    assert observations['account_id'] == explorer['account_id'] == ACCOUNT
    plan = observations['plan']
    assert plan['accountId'] == ACCOUNT
    assert plan['accountPlanType'] == 'FREE' and plan['accountPlanStatus'] == 'ACTIVE'
    assert plan['accountPlanRemainingCredits']['unit'] == 'USD'
    expiry = datetime.fromisoformat(plan['accountPlanExpirationDate'])
    observed = datetime.fromisoformat(observations['plan_observed_at'])
    assert expiry > observed
    budget = D(allowance['approved_monthly_project_allowance_usd'])
    assert budget == D('12.89')
    assert D(str(plan['accountPlanRemainingCredits']['amount'])) >= budget
    assert not observations['mutations'] and not explorer['mutations']
    assert approval['max_requests'] == 4 and D(approval['max_query_fee_usd']) == D('.04')
    count = explorer['requests_attempted']
    assert type(count) is int and 0 < count <= approval['max_requests']
    assert not explorer.get('error_code') and explorer['complete']

    requests = [explorer['request']] + [r['request'] for r in explorer['additional_reads']]
    assert count == len(requests)
    account_filter = {'Dimensions': {'Key': 'LINKED_ACCOUNT', 'Values': [ACCOUNT]}}
    for request in requests:
        filters = request['Filter']
        assert filters == account_filter or (isinstance(filters, dict) and account_filter in filters.get('And', []))
    latest = next(r['response'] for r in explorer['additional_reads'] if r['name'] == 'latest_monthly')
    assert not latest.get('NextPageToken')
    assert latest['GroupDefinitions'] == [{'Type': 'DIMENSION', 'Key': 'SERVICE'},
                                           {'Type': 'DIMENSION', 'Key': 'RECORD_TYPE'}]
    monthly = []
    for period in latest['ResultsByTime']:
        totals = {}
        for group in period['Groups']:
            metric = group['Metrics']['UnblendedCost']
            assert metric['Unit'] == 'USD'
            value = D(metric['Amount'])
            assert value.is_finite()
            kind = group['Keys'][1]
            totals[kind] = totals.get(kind, D(0)) + value
        net = sum(totals.values(), D(0))
        cents = net.quantize(D('.01'), rounding=ROUND_HALF_UP)
        if cents == 0:
            cents = cents.copy_abs()
        assert cents <= 0, 'positive net charge requires a new funding decision'
        assert 'Tax' in totals
        monthly.append({'period': period['TimePeriod'], 'estimated': period['Estimated'],
            'totals_by_record_type_usd': {k: str(v) for k, v in totals.items()},
            'net_raw_usd': str(net), 'net_at_currency_precision_usd': str(cents)})

    daily = next(r['response'] for r in explorer['additional_reads'] if r['name'] == 'bedrock_daily')
    assert not daily.get('NextPageToken')
    assert daily['GroupDefinitions'] == [{'Type': 'DIMENSION', 'Key': 'USAGE_TYPE'},
                                         {'Type': 'DIMENSION', 'Key': 'RECORD_TYPE'}]
    tokens = {'input': D(0), 'output': D(0)}
    bedrock_cost, bedrock_credit = D(0), D(0)
    for period in daily['ResultsByTime']:
        for group in period['Groups']:
            usage_type, kind = group['Keys']
            assert usage_type.startswith('APS2-Qwen3Coder-30B-A3B-')
            metric = group['Metrics']['UnblendedCost']
            assert metric['Unit'] == 'USD'
            amount = D(metric['Amount'])
            if kind == 'Credit':
                bedrock_credit += amount
            elif kind == 'Usage':
                direction = 'input' if usage_type.endswith('-input-tokens') else 'output'
                assert usage_type.endswith('-' + direction + '-tokens')
                quantity = group['Metrics']['UsageQuantity']
                assert quantity['Unit'] == '1K tokens'
                tokens[direction] += D(quantity['Amount']) * 1000
                bedrock_cost += amount
            else:
                raise AssertionError('unexpected Bedrock record type')
    assert tokens['input'] == D(usage['reported_input_tokens'])
    assert tokens['output'] == D(usage['reported_output_tokens'])
    assert bedrock_cost + bedrock_credit == 0
    rates = model['prices']
    expected_cost = sum(tokens[k] * D(rates['model_' + k]['pricePerUnit']['USD']) for k in tokens)
    assert expected_cost == bedrock_cost
    reserved = D(str(usage['reserved_or_measured_usd']))
    assert reserved >= bedrock_cost

    subtotal = D(0)
    for component in model['components']:
        quantity, rate = D(component['quantity']), D(component['usd_per_unit'])
        assert quantity >= 0 and rate >= 0
        assert rate == D(rates[component['rate_key']]['pricePerUnit']['USD'])
        assert quantity * rate == D(component['subtotal_usd'])
        subtotal += quantity * rate
    assert subtotal == D(model['quoted_component_subtotal_usd'])
    scenario = (subtotal + D(model['unvalidated_overhead_reserve_usd'])).quantize(D('.01'), rounding=ROUND_UP)
    assert scenario == budget
    return {'task': 'T39', 'completed_at': datetime.now(timezone.utc).isoformat(),
        'assessment_complete': True, 'funding_gate': 'GO_BOUNDED_FREE_PLAN_PILOT',
        'account_id': ACCOUNT, 'plan': plan, 'plan_observed_at': observations['plan_observed_at'],
        'monthly_project_allowance_usd': str(budget), 'monthly_account_costs': monthly,
        'billing_reconciled_scope': 'Available account-scoped Cost Explorer data; November is estimated, not a final invoice or real-time reading',
        'final_invoice_reconciled': False, 'individual_promotional_grant_terms_verified': False,
        'coverage_basis': 'Verified FREE/ACTIVE account plan, observed credit offsets and AWS Free-plan no-charge contract for permitted services; not assumed individual promotional-grant terms',
        'bedrock_reported_tokens_matched': {k: str(v) for k, v in tokens.items()},
        'bedrock_estimated_usage_charge_usd': str(bedrock_cost),
        'bedrock_estimated_credit_offset_usd': str(bedrock_credit),
        't35_reserved_or_measured_usd_preserved': str(reserved),
        't35_unknown_call_reservation_released': False,
        't35_unknown_usage_calls': usage['unknown_usage_calls'],
        'arithmetic_components_verified': len(model['components']),
        'scenario_monthly_usd': str(scenario), 'scenario_price_observation_date': '2026-11-03',
        'unvalidated_overhead_reserve_usd': model['unvalidated_overhead_reserve_usd'],
        'cost_explorer_requests_attempted': count,
        'query_fee_reserved_usd': str(D(count) * D('.01')),
        'query_fee_ceiling_usd': approval['max_query_fee_usd'],
        'query_fees_final_billed_amount_verified': False,
        'fixed_shutdown_utc': '2027-04-13T20:43:30+00:00',
        'effective_funding_stop_utc': min(expiry, datetime(2027, 4, 13, 20, 43, 30, tzinfo=timezone.utc)).isoformat(),
        'dispatch_funding_max_age_seconds': 900,
        'hard_aws_billing_cap': False, 'account_plan_upgrade_authorized': False,
        'full_hosted_live_activation_authorized': False,
        'runtime_or_infrastructure_changed': False,
        'conditions': ['Remain FREE/ACTIVE with fresh sufficient credit observations',
            'Only services/features usable without upgrading the plan or changing organization controls',
            'Stay within the approved USD 12.89/month project allowance and existing stage limits',
            'Verify new-stage eligibility, runtime permissions and measured usage before activating each stage',
            'Stop on stale funding, plan drift, exhaustion or the earlier funding/fixed deadline',
            'Keep post-expiry local/offline fallback and export recovery data before expiry']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-dir', type=Path, default=Path('docs/evidence'))
    args = parser.parse_args()
    names = ['t39-followup-observations.json', 't39-cost-explorer.json', 't39-cost-model.json',
             't35-model-usage.json', 't39-owner-approval.json', 't39-billing-query-approval.json']
    paths = [args.evidence_dir / name for name in names]
    report = reconcile(*(json.loads(path.read_text(encoding='utf-8')) for path in paths))
    report['sources_sha256'] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    report['reconciler_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    (args.evidence_dir / 't39-funding-closure.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'task': 'T39', 'funding_gate': report['funding_gate'],
        'api_requests': report['cost_explorer_requests_attempted'],
        'monthly_project_allowance_usd': report['monthly_project_allowance_usd']}))


if __name__ == '__main__':
    main()
