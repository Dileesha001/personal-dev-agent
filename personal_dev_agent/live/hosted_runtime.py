"""T41 runtime: reference-only delivery, durable coordinator and model stage."""
import json
import logging
import os
from pathlib import Path
import re

from .cloud_admission import CONTROL_KEY, admitted, valid_generation
from .cloud_usage import CloudUsageLedger, runtime_records
from .hosted_jobs import HostedModelJobs
from .limits import LimitError


def configuration():
    value = json.loads(Path(__file__).with_name('hosted-config.json').read_text())
    if (value['account_id'] != '145305170734' or value['region'] != 'ap-southeast-2'
            or value['table'] != 'personal-dev-agent-live-control'):
        raise LimitError('invalid_hosted_configuration')
    return value


def session_client(service):
    import boto3
    from botocore.config import Config
    session = boto3.Session(region_name='ap-southeast-2')
    client = session.client(service, endpoint_url=f'https://{service}.ap-southeast-2.amazonaws.com',
        config=Config(region_name='ap-southeast-2', connect_timeout=2, read_timeout=10,
                      retries={'total_max_attempts': 1}, ignore_configured_endpoint_urls=True, proxies={}))
    return session, client


def model_jobs(*, send=None, owner=None):
    from personal_dev_agent.state.cloud import runtime_table
    config = configuration()
    if owner is not None and owner != config['owner']:
        raise LimitError('invalid_owner')
    session, _ = session_client('sts')
    operational = runtime_table(session, config['runtime_table'])
    records = runtime_records(session, config['table'])
    def generation():
        item = operational.get_item(Key=CONTROL_KEY, ConsistentRead=True).get('Item', {})
        if not valid_generation(item.get('generation')):
            raise LimitError('live_disabled')
        return str(int(item['generation']))
    def github_read(job_id, cancellation):
        from botocore.config import Config
        from personal_dev_agent.github.auth import GitHubError
        function = config.get('github_reader_version_arn', '')
        if not re.fullmatch(r'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-github-reader:[1-9][0-9]*', function):
            raise GitHubError('github_hosted_reader_unavailable')
        if cancellation.is_set():
            raise GitHubError('github_read_cancelled')
        client = session.client('lambda', endpoint_url='https://lambda.ap-southeast-2.amazonaws.com',
            config=Config(connect_timeout=2, read_timeout=125, retries={'total_max_attempts': 1},
                          ignore_configured_endpoint_urls=True, proxies={}))
        try:
            response = client.invoke(FunctionName=function, InvocationType='RequestResponse',
                                     Payload=json.dumps({'job_id': job_id}).encode())
            with response['Payload'] as body:
                raw = body.read(14001)
            if response.get('FunctionError') or response['StatusCode'] != 200 or len(raw) > 14000:
                raise GitHubError('github_hosted_read_failed')
            return json.loads(raw)
        except GitHubError:
            raise
        except Exception:
            raise GitHubError('github_hosted_read_unavailable') from None
    return HostedModelJobs(CloudUsageLedger(records), owner=config['owner'],
        admitted=lambda: admitted(operational), generation=generation, send=send, github_read=github_read)


def github_reader_handler(event, context):
    """Broker reads only a claimed job's immutable selection, never caller scope."""
    from personal_dev_agent.github.auth import GitHubError
    from personal_dev_agent.github.hosted import SecretBinding, runtime_secret, HostedTokenBroker
    from personal_dev_agent.github.hosted_reads import BoundedAPI, inspect_context
    try:
        if type(event) is not dict or set(event) != {'job_id'}:
            raise GitHubError('github_invalid_job_reference')
        jobs = model_jobs()
        job = jobs._read(event['job_id'])
        if job['phase'] != 'claimed' or 'github_json' not in job['document']:
            raise GitHubError('github_job_not_claimed')
        def allowed():
            try:
                jobs.ledger.check(event['job_id'])
                return jobs.admitted() is True and jobs.generation() == job['document']['operating_generation']
            except LimitError:
                return False
        binding = SecretBinding(**configuration()['github_secret_binding'])
        source = runtime_secret(binding, admitted=allowed)
        return inspect_context(json.loads(job['document']['github_json']),
                               HostedTokenBroker(source, api=BoundedAPI(allowed)))
    except Exception:
        raise RuntimeError('github_hosted_read_unavailable') from None


def api_jobs(owner):
    # API commits job and outbox together. Only the filtered stream relay sends.
    return model_jobs(owner=owner)


def model_handler(event, context):
    try:
        result = model_jobs().run(event)
        # The durable checkpoint contains references and counters, never text.
        return {k: result[k] for k in ('id', 'status', 'usage')}
    except Exception:
        raise RuntimeError('hosted_model_stage_unavailable') from None


def relay_handler(event, context):
    config = configuration()
    records = event.get('Records', [])
    if len(records) != 1:
        raise LimitError('invalid_outbox_delivery')
    record = records[0]
    expected = 'arn:aws:dynamodb:ap-southeast-2:145305170734:table/personal-dev-agent-live-control/stream/'
    if record.get('eventSource') != 'aws:dynamodb' or not record.get('eventSourceARN', '').startswith(expected):
        raise LimitError('invalid_outbox_delivery')
    image = record.get('dynamodb', {}).get('NewImage', {})
    job_id = image.get('job_id', {}).get('S', '')
    if (record.get('eventName') != 'INSERT' or image.get('pk') != {'S': 'live#v1'}
            or not re.fullmatch('[a-f0-9]{64}', job_id) or image.get('sk') != {'S': 'outbox#' + job_id}
            or image.get('phase') != {'S': 'model'} or image.get('sequence') != {'N': '1'}):
        raise LimitError('invalid_outbox_delivery')
    _, queue = session_client('sqs')
    queue.send_message(QueueUrl=config['queue_url'], MessageBody=json.dumps(
        {'job_id': job_id, 'phase': 'model', 'sequence': 1}))
    return {'batchItemFailures': []}


def coordinate(event, context):
    config = configuration()
    function = config['model_version_arn']
    if not re.fullmatch(r'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-live-model:[1-9][0-9]*', function):
        raise LimitError('invalid_model_version')
    return context.invoke(function_name=function, payload=event, name='model-stage')


def coordinator_handler(event, context):
    from aws_durable_execution_sdk_python import durable_execution
    logging.getLogger('aws_durable_execution_sdk_python').setLevel(logging.CRITICAL)
    _, client = session_client('lambda')
    return durable_execution(boto3_client=client)(coordinate)(event, context)


def starter_handler(event, context):
    config = configuration()
    records = event.get('Records', [])
    if (len(records) != 1 or records[0].get('eventSource') != 'aws:sqs'
            or records[0].get('eventSourceARN') != config['queue_arn']):
        raise LimitError('invalid_queue_delivery')
    body = records[0]['body']
    if not isinstance(body, str) or len(body) > 256:
        raise LimitError('invalid_job_reference')
    reference = json.loads(body)
    if (set(reference) != {'job_id', 'phase', 'sequence'} or reference['phase'] != 'model'
            or type(reference['sequence']) is not int or reference['sequence'] != 1):
        raise LimitError('invalid_job_reference')
    jobs = model_jobs()
    job_id = reference['job_id']
    jobs._read(job_id)
    key = 'start#' + job_id
    old = jobs.records.get(key)
    if old is not None:
        return {'batchItemFailures': []}
    if jobs.get(job_id)['status'] != 'queued' or jobs.admitted() is not True:
        return {'batchItemFailures': []}
    try:
        jobs.ledger.check(job_id)
    except LimitError:
        jobs.cancel(job_id)
        return {'batchItemFailures': []}
    jobs.records.commit({key: (None, {'state': 'dispatch_intent', 'job_id': job_id})})
    # Intent is permanent. A lost start response never causes another invoke.
    function = os.environ.get('T41_COORDINATOR_VERSION_ARN', config.get('coordinator_version_arn', ''))
    if not re.fullmatch(r'arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-live-controller:[1-9][0-9]*', function):
        raise LimitError('invalid_controller_version')
    _, client = session_client('lambda')
    response = client.invoke(FunctionName=function, InvocationType='Event',
        DurableExecutionName=job_id, Payload=json.dumps(reference).encode())
    payload = response.get('Payload')
    if payload is not None:
        payload.close()
    if response['StatusCode'] != 202:
        raise LimitError('durable_start_unconfirmed')
    intent = jobs.records.get(key)
    jobs.records.commit({key: (intent, {**intent, 'state': 'accepted'})})
    return {'batchItemFailures': []}
