"""Owner-only T41 funding window. No browser/model route can call this helper."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from .aws_session import setup_session
from personal_dev_agent.adapters.models.bedrock import ACCOUNT_ID, MODEL_ID, REGION
from personal_dev_agent.live.cloud_admission import admitted
from personal_dev_agent.live.cloud_usage import CloudUsageLedger, DynamoRecords
from personal_dev_agent.live.limits import LiveLimits, SHUTDOWN
from personal_dev_agent.live.operations import funding_reason


def main():
    from botocore.config import Config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['status', 'authorize', 'enable-test', 'resume-test', 'disable'])
    args = parser.parse_args()
    session = setup_session()
    # setup_session already freezes temporary credentials and checks the account.
    # Owner CLI traffic uses the workstation's normal HTTPS proxy; Lambda's
    # hardened runtime factory continues to disallow configured proxy overrides.
    owner_client = session.client('dynamodb', region_name=REGION,
        endpoint_url='https://dynamodb.ap-southeast-2.amazonaws.com', config=Config(
            connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1},
            ignore_configured_endpoint_urls=True))
    ledger = CloudUsageLedger(DynamoRecords(owner_client, 'personal-dev-agent-live-control'))
    control = ledger.records.get('control')
    if args.operation == 'status':
        print(json.dumps({'present': control is not None, 'enabled': False if control is None else control['enabled'],
                          'active_job': '' if control is None else control['active']}))
        return
    if args.operation == 'disable':
        if control is not None and control['enabled']:
            ledger.disable()
        for receipt_path in (Path('.setup-temp/t41-live-window.json'), Path('.setup-temp/live-owner-window.json')):
            if receipt_path.exists():
                saved = json.loads(receipt_path.read_text())
                saved.update(last_disabled_at=datetime.now(timezone.utc).isoformat(), live_enabled_after_operation=False)
                receipt_path.write_text(json.dumps(saved, indent=2) + '\n', encoding='utf-8')
        print(json.dumps({'live_enabled': False, 'reservations_preserved': True}))
        return
    receipt_path = Path('.setup-temp/live-owner-window.json' if args.operation == 'authorize' else '.setup-temp/t41-live-window.json')
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    if receipt_path.exists() and args.operation == 'enable-test':
        raise RuntimeError('test_window_intent_exists_reconcile_before_reenable')
    if args.operation == 'resume-test':
        if not receipt_path.exists() or control is None or control['enabled'] or control['active']:
            raise RuntimeError('test_resume_requires_existing_closed_window_and_no_active_job')
        calls = owner_client.query(TableName='personal-dev-agent-live-control', Select='COUNT', ConsistentRead=True,
            KeyConditionExpression='pk = :pk AND begins_with(sk, :prefix)',
            ExpressionAttributeValues={':pk': {'S': 'live#v1'}, ':prefix': {'S': 'call#'}})
        if calls.get('LastEvaluatedKey') or calls['Count'] >= 3:
            raise RuntimeError('approved_test_call_envelope_exhausted')
    closure = json.loads(Path('docs/evidence/t39-funding-closure.json').read_text())
    if args.operation == 'authorize':
        approval = json.loads(Path('docs/evidence/t39-owner-approval.json').read_text())
        permitted = approval['approved_monthly_project_allowance_usd'] == '12.89'
    else:
        approval = json.loads(Path('docs/evidence/t41-owner-deployment-approval.json').read_text())
        permitted = approval['max_model_test_calls'] == 3 and approval['model_daily_window_allowance_usd'] == '0.02'
    if not permitted or closure['funding_gate'] != 'GO_BOUNDED_FREE_PLAN_PILOT':
        raise RuntimeError('test_funding_approval_missing')
    stack = session.client('cloudformation', region_name=REGION, config=Config(
        connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1})).describe_stacks(
            StackName='personal-dev-agent-login')['Stacks'][0]
    if not stack['StackId'].startswith('arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-login/'):
        raise RuntimeError('operational_stack_mismatch')
    outputs = {item['OutputKey']: item['OutputValue'] for item in stack['Outputs']}
    from personal_dev_agent.state.cloud import runtime_table
    if not admitted(runtime_table(session, outputs['StateTable'])):
        raise RuntimeError('operational_admission_disabled')
    options = Config(connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1})
    plan = session.client('freetier', region_name='us-east-1', config=options).get_account_plan_state()
    availability = session.client('bedrock', region_name=REGION, config=options).get_foundation_model_availability(modelId=MODEL_ID)
    if (funding_reason(plan, time.time()) is not None or availability['authorizationStatus'] != 'AUTHORIZED'
            or availability['regionAvailability'] != 'AVAILABLE'
            or availability['entitlementAvailability'] != 'AVAILABLE'):
        raise RuntimeError('test_funding_denied')
    now = time.time()
    funding = {'account_id': ACCOUNT_ID, 'region': REGION, 'model_id': MODEL_ID,
        'plan': 'FREE', 'status': 'ACTIVE', 'model_available': True,
        'credit_coverage_confirmed': True, 'remaining_usd': float(plan['accountPlanRemainingCredits']['amount']),
        'observed_at': now, 'expires_at': min(plan['accountPlanExpirationDate'].timestamp(), SHUTDOWN)}
    output_limit = 1024 if args.operation == 'authorize' else 128
    receipt = json.loads(receipt_path.read_text()) if args.operation == 'resume-test' else {'intent_at': datetime.now(timezone.utc).isoformat(), 'max_model_test_calls': 3 if args.operation != 'authorize' else None,
        'purpose': 'owner_authorization' if args.operation == 'authorize' else 't41_verification',
        'daily_window_microusd': 20000, 'account_id': ACCOUNT_ID, 'region': REGION,
        'funding_basis': 'T39 verified active Free-plan contract and current plan/model reads',
        'funding_observed_at': now, 'enabled_confirmed': False}
    receipt_path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    if args.operation == 'resume-test':
        ledger.records.commit({'control': (control, {**control, 'enabled': True,
            'generation': int(control['generation']) + 1, 'funding_json': json.dumps(funding, allow_nan=False)})})
        receipt['resumed_with_existing_charges_preserved'] = True
    else:
        ledger.authorize(funding, LiveLimits(output_tokens=output_limit))
    receipt['enabled_confirmed'] = True
    receipt['live_enabled_after_operation'] = True
    receipt['latest_funding_observed_at'] = now
    receipt_path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'live_enabled': True, 'output_token_ceiling': output_limit, 'funding_max_age_seconds': 900}))


if __name__ == '__main__':
    main()
