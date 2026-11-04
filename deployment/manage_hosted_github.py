"""Owner-only T42 acceptance window; preserve all prior authority and charges."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from .aws_session import setup_session
from personal_dev_agent.live.cloud_admission import admitted
from personal_dev_agent.live.cloud_usage import CloudUsageLedger, DynamoRecords
from personal_dev_agent.live.limits import SHUTDOWN
from personal_dev_agent.live.operations import funding_reason
from personal_dev_agent.adapters.models.bedrock import MODEL_ID


def main():
    from botocore.config import Config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['enable-test', 'resume-test', 'status', 'disable'])
    args = parser.parse_args()
    session = setup_session()
    options = Config(connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1}, ignore_configured_endpoint_urls=True)
    def client(service, region='ap-southeast-2'):
        return session.client(service, region_name=region, config=options)
    ddb = client('dynamodb')
    ledger = CloudUsageLedger(DynamoRecords(ddb, 'personal-dev-agent-live-control'))
    control = ledger.records.get('control')
    count = ddb.query(TableName='personal-dev-agent-live-control', Select='COUNT', ConsistentRead=True,
        KeyConditionExpression='pk = :pk AND begins_with(sk, :prefix)',
        ExpressionAttributeValues={':pk': {'S': 'live#v1'}, ':prefix': {'S': 'call#'}})
    if count.get('LastEvaluatedKey'): raise RuntimeError('test_call_inventory_truncated')
    receipt_path = Path('.setup-temp/t42-live-window.json')
    report = json.loads(receipt_path.read_text()) if receipt_path.exists() else {}
    def save(): receipt_path.write_text(json.dumps(report, indent=2) + '\n')
    if args.operation == 'status':
        print(json.dumps({'enabled': control['enabled'], 'active_job': control['active'],
                          'total_provider_permits': count['Count'], 'window_microusd': int(control['window_cost'])})); return
    if args.operation == 'disable':
        if control['enabled']: ledger.disable()
        if report:
            report.update(enabled=False, disabled_at=datetime.now(timezone.utc).isoformat()); save()
        print(json.dumps({'enabled': False, 'reservations_preserved': True})); return
    approval = json.loads(Path('docs/evidence/t42-owner-deployment-approval.json').read_text())
    if approval.get('approved') is not True or approval.get('max_new_model_test_calls') != 2:
        raise RuntimeError('t42_test_approval_missing')
    if control['enabled'] or control['active']: raise RuntimeError('test_window_requires_disabled_idle_authority')
    if args.operation == 'enable-test' and report: raise RuntimeError('test_window_intent_exists')
    if args.operation == 'resume-test' and not report: raise RuntimeError('test_window_intent_missing')
    if report and count['Count'] - report['baseline_provider_permits'] >= 2:
        raise RuntimeError('t42_test_call_envelope_exhausted')
    from personal_dev_agent.state.cloud import runtime_table
    config = json.loads(Path('.setup-temp/t41-config.json').read_text())
    if not admitted(runtime_table(session, config['runtime_table'])):
        raise RuntimeError('operational_admission_disabled')
    plan = client('freetier', 'us-east-1').get_account_plan_state()
    availability = client('bedrock').get_foundation_model_availability(modelId=MODEL_ID)
    if (funding_reason(plan, time.time()) is not None or availability.get('authorizationStatus') != 'AUTHORIZED'
            or availability.get('regionAvailability') != 'AVAILABLE' or availability.get('entitlementAvailability') != 'AVAILABLE'):
        raise RuntimeError('t42_test_funding_denied')
    now = time.time()
    funding = {'account_id': '145305170734', 'region': 'ap-southeast-2', 'model_id': MODEL_ID,
        'plan': 'FREE', 'status': 'ACTIVE', 'model_available': True, 'credit_coverage_confirmed': True,
        'remaining_usd': float(plan['accountPlanRemainingCredits']['amount']), 'observed_at': now,
        'expires_at': min(plan['accountPlanExpirationDate'].timestamp(), SHUTDOWN)}
    if not report:
        report = {'task': 'T42', 'intent_at': datetime.now(timezone.utc).isoformat(),
            'baseline_provider_permits': count['Count'], 'max_new_model_test_calls': 2,
            'prior_window_microusd': int(control['window_cost']), 'enabled': False}
        save()
    limits = dict(control['limits']); limits['output_tokens'] = min(128, limits['output_tokens'])
    ledger.records.commit({'control': (control, {**control, 'enabled': True,
        'generation': int(control['generation']) + 1, 'funding_json': json.dumps(funding), 'limits': limits})})
    report.update(enabled=True, funding_observed_at=now, prior_charges_preserved=True); save()
    print(json.dumps({'enabled': True, 'max_new_test_calls': 2, 'prior_charges_preserved': True}))


if __name__ == '__main__': main()
