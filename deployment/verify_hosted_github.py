"""One approved service job through T42's real reader/model pipeline."""
from datetime import datetime, timezone
import hashlib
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
    path = Path('.setup-temp/t42-automated-live.json')
    if path.exists(): raise RuntimeError('t42_test_intent_exists_reconcile_without_repeating')
    session = setup_session()
    config = json.loads(Path('.setup-temp/t41-config.json').read_text())
    options = Config(connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1}, ignore_configured_endpoint_urls=True)
    ddb = session.client('dynamodb', region_name='ap-southeast-2', config=options)
    records = DynamoRecords(ddb, config['table'])
    operational = runtime_table(session, config['runtime_table'])
    jobs = HostedModelJobs(CloudUsageLedger(records), owner=config['owner'], admitted=lambda: admitted(operational),
        generation=lambda: str(int(operational.get_item(Key=CONTROL_KEY, ConsistentRead=True)['Item']['generation'])))
    selected = {'repository': 'Dileesha001/personal-dev-agent-sandbox',
                'revision': '7989d1fb1bcb5606d8cac335325d527be7837ad3', 'path': 'slug.py'}
    request_id = 't42-service-' + uuid.uuid4().hex
    report = {'task': 'T42', 'intent_at': datetime.now(timezone.utc).isoformat(),
              'source': 'Owner-created outbox; real stream/queue/durable reader/model path',
              'through_authenticated_browser': False, 'request_id': request_id, 'selected': selected}
    def save(): path.write_text(json.dumps(report, indent=2) + '\n')
    save()
    job = jobs.submit('T42-service-check: name the repository and commit, then summarize the selected file in one short sentence.',
                      request_id=request_id, github=selected)
    report['job_id'] = job['id']; save()
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        result = jobs.get(job['id'])
        report.update(status=result['status'], usage=result['usage'])
        save()
        if result['status'] not in {'queued', 'running'}: break
        time.sleep(2)
    evidence = result['snapshot'].get('github', {})
    report.update(saved_context_verified=(evidence.get('revision') == selected['revision']
        and evidence.get('repository') == selected['repository'] and evidence.get('file', {}).get('data', {}).get('path') == selected['path']),
        evidence_sha256=evidence.get('evidence_sha256'),
        response_saved=len(result['snapshot']['messages']) == 2,
        stable_reconnect=jobs.find(request_id) == result)
    report['all_passed'] = (report['saved_context_verified'] and report['response_saved'] and report['stable_reconnect']
        and result['status'] == 'completed' and result['usage']['calls'] == 1)
    save(); print(json.dumps(report))
    if not report['all_passed']: raise RuntimeError('t42_live_acceptance_unconfirmed')


if __name__ == '__main__': main()
