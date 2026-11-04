"""One approved owner-created job through the real stream/queue/durable model path.

This is automated service acceptance, not authenticated browser acceptance.
It never retries an unknown submit or frees an unresolved reservation.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import uuid

from .aws_session import setup_session
from personal_dev_agent.live.cloud_admission import CONTROL_KEY, admitted
from personal_dev_agent.live.cloud_usage import CloudUsageLedger, DynamoRecords
from personal_dev_agent.live.hosted_jobs import HostedModelJobs
from personal_dev_agent.state.cloud import runtime_table


def main():
    from botocore.config import Config
    report_path = Path('.setup-temp/t41-automated-live.json')
    if report_path.exists():
        raise RuntimeError('live_test_intent_exists_inspect_before_retry')
    config = json.loads(Path('.setup-temp/t41-config.json').read_text())
    session = setup_session()
    options = Config(connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1},
                     ignore_configured_endpoint_urls=True)
    client = session.client('dynamodb', region_name='ap-southeast-2',
        endpoint_url='https://dynamodb.ap-southeast-2.amazonaws.com', config=options)
    records = DynamoRecords(client, config['table'])
    operational = runtime_table(session, config['runtime_table'])
    jobs = HostedModelJobs(CloudUsageLedger(records), owner=config['owner'],
        admitted=lambda: admitted(operational),
        generation=lambda: str(int(operational.get_item(Key=CONTROL_KEY, ConsistentRead=True)['Item']['generation'])))
    request_id = 't41-service-' + uuid.uuid4().hex
    receipt = {'task': 'T41', 'source': 'Owner setup writes exact job/outbox; real stream, SQS and durable Lambda stages',
        'through_authenticated_browser': False, 'request_id': request_id,
        'intent_at': datetime.now(timezone.utc).isoformat(), 'model_test_request_intents': 1}
    def save(): report_path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    save()
    job = jobs.submit('Reply with READY only.', request_id=request_id)
    receipt['job_id'] = job['id']
    save()
    deadline = time.monotonic() + 130
    while time.monotonic() < deadline:
        saved = jobs.get(job['id'])
        receipt['status'] = saved['status']
        receipt['usage'] = saved['usage']
        receipt['response_saved'] = len(saved['snapshot']['messages']) > 1
        save()
        if saved['status'] not in {'queued', 'running'}:
            break
        time.sleep(2)
    receipt['reconnect_same_record'] = jobs.find(request_id) == saved
    receipt['one_provider_permit'] = saved['usage']['calls'] == 1
    receipt['all_passed'] = (saved['status'] == 'completed' and receipt['response_saved']
                            and receipt['one_provider_permit'] and receipt['reconnect_same_record'])
    save()
    print(json.dumps({k: v for k, v in receipt.items() if k != 'request_id'}))
    if not receipt['all_passed']:
        raise RuntimeError('live_model_acceptance_unconfirmed')


if __name__ == '__main__':
    main()
