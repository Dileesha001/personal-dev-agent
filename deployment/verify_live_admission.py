"""Real DynamoDB admission races in disposable, runtime-inaccessible namespaces.

No provider calls. Cleanup verifies every exact key belongs to this run before
deleting synthetic test records; the live#v1 namespace is never modified.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time
import uuid

from .aws_session import setup_session
from personal_dev_agent.adapters.models.contract import Message, ModelRequest
from personal_dev_agent.adapters.models.bedrock import ACCOUNT_ID, MODEL_ID, REGION, encode_request
from personal_dev_agent.live.cloud_usage import CloudUsageLedger, DynamoRecords
from personal_dev_agent.live.limits import LimitError


class VerificationRecords(DynamoRecords):
    def __init__(self, client, namespace):
        super().__init__(client, 'personal-dev-agent-live-control')
        self.namespace = namespace

    def key(self, name):
        return {'pk': self.namespace, 'sk': name}


def main():
    from botocore.config import Config
    session = setup_session()
    client = session.client('dynamodb', region_name=REGION, config=Config(
        connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1}))
    run = uuid.uuid4().hex
    namespaces = ['verification#t41-' + run + '-race', 'verification#t41-' + run + '-cancel']
    now = [time.time()]
    funding = dict(account_id=ACCOUNT_ID, region=REGION, model_id=MODEL_ID, plan='FREE', status='ACTIVE',
        model_available=True, credit_coverage_confirmed=True, remaining_usd=10,
        observed_at=now[0], expires_at=now[0] + 3600)
    report = {'task': 'T41', 'observed_at': datetime.now(timezone.utc).isoformat(),
        'source': 'Real DynamoDB transactions with synthetic funding in runtime-inaccessible verification namespaces',
        'model_calls': 0, 'live_authority_modified': False, 'checks': {}}
    path = Path('.setup-temp/t41-native-admission.json')
    def save(): path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    request = ModelRequest((Message('user', 'Synthetic admission test.'),), (), 128, 30)
    try:
        records = VerificationRecords(client, namespaces[0])
        ledger = CloudUsageLedger(records, clock=lambda: now[0])
        ledger.authorize(funding)
        barrier = threading.Barrier(4)
        def start(index):
            controller = CloudUsageLedger(VerificationRecords(client, namespaces[0]), clock=lambda: now[0])
            barrier.wait()
            try: return controller.start_job('race-' + str(index), request_digest='a' * 64)
            except LimitError: return None
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(start, range(4)))
        winners = [value for value in results if value is not None]
        if len(winners) != 1:
            raise RuntimeError('native_concurrency_boundary_failed')
        report['checks']['four_controllers_one_active_slot'] = True
        job = winners[0]
        call = ledger.reserve(job, request)
        ledger.dispatch(job, call, encode_request(request))
        reopened = CloudUsageLedger(VerificationRecords(client, namespaces[0]), clock=lambda: now[0])
        try: reopened.dispatch(job, call, encode_request(request))
        except LimitError: report['checks']['restarted_dispatch_denied'] = True
        else: raise RuntimeError('native_duplicate_dispatch_allowed')
        ledger.settle(call, error_code='timeout')
        now[0] += 901
        try: reopened.finish_job(job)
        except LimitError: report['checks']['uncertain_call_holds_slot_after_expiry'] = True
        else: raise RuntimeError('native_unknown_usage_released')
        ledger.disable()
        if records.get('control')['active'] != job:
            raise RuntimeError('native_disable_released_slot')
        report['checks']['disable_preserves_slot_and_charges'] = True
        now[0] = time.time()
        records2 = VerificationRecords(client, namespaces[1])
        ledger2 = CloudUsageLedger(records2, clock=lambda: now[0])
        ledger2.authorize({**funding, 'observed_at': now[0]})
        job2 = ledger2.start_job('cancel', request_digest='b' * 64)
        call2 = ledger2.reserve(job2, request)
        before = records2.get('job#' + job2)['tokens']
        ledger2.cancel(job2)
        try: ledger2.dispatch(job2, call2, encode_request(request))
        except LimitError: report['checks']['cancel_before_dispatch_denied'] = True
        else: raise RuntimeError('native_cancelled_dispatch_allowed')
        ledger2.settle(call2, error_code='disabled')
        ledger2.finish_job(job2)
        if records2.get('job#' + job2)['tokens'] != before or records2.get('control')['active']:
            raise RuntimeError('native_cancel_accounting_failed')
        report['checks']['undispatched_cancel_releases_slot_without_refunding'] = True
        save()
    finally:
        removed = 0
        for namespace in namespaces:
            if not namespace.startswith('verification#t41-' + run + '-') or namespace == 'live#v1':
                raise RuntimeError('verification_cleanup_scope_mismatch')
            items = client.query(TableName='personal-dev-agent-live-control', ConsistentRead=True,
                KeyConditionExpression='pk = :pk', ExpressionAttributeValues={':pk': {'S': namespace}})
            if items.get('LastEvaluatedKey'):
                raise RuntimeError('verification_cleanup_inventory_truncated')
            for item in items.get('Items', []):
                if item['pk'] != {'S': namespace}:
                    raise RuntimeError('verification_cleanup_key_mismatch')
            for item in items.get('Items', []):
                client.delete_item(TableName='personal-dev-agent-live-control', Key={'pk': item['pk'], 'sk': item['sk']},
                    ConditionExpression='pk = :pk', ExpressionAttributeValues={':pk': {'S': namespace}})
                removed += 1
            after = client.query(TableName='personal-dev-agent-live-control', ConsistentRead=True, Select='COUNT',
                KeyConditionExpression='pk = :pk', ExpressionAttributeValues={':pk': {'S': namespace}})
            if after['Count'] or after.get('LastEvaluatedKey'):
                raise RuntimeError('verification_cleanup_unconfirmed')
        report['synthetic_records_removed'] = removed
        report['verification_namespaces_empty'] = True
        save()
    report['all_passed'] = len(report['checks']) == 6 and all(report['checks'].values())
    save()
    print(json.dumps(report))


if __name__ == '__main__':
    main()
