"""Shared live accounting, separate from restorable conversation snapshots.

All transitions compare every participating record's revision in one transaction.
No TTL, lease expiry, process restart or failed acknowledgement refunds usage or
releases a dispatched call. No clients, authorization or network work on import.
"""
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import time
import uuid

from .limits import (LimitError, LiveLimits, SHUTDOWN, cost_microusd,
                     funding_check, payload_digest, reserve_tokens)
from personal_dev_agent.adapters.models.bedrock import encode_request


def runtime_records(session, table_name):
    """Pin the shared authority to the agent account, Sydney and one SDK attempt."""
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError
    config = Config(region_name='ap-southeast-2', connect_timeout=2, read_timeout=4,
        retries={'total_max_attempts': 1}, ignore_configured_endpoint_urls=True, proxies={})
    credentials = session.get_credentials()
    if credentials is None:
        raise LimitError('authority_identity_mismatch')
    frozen = credentials.get_frozen_credentials()
    if not frozen.token:
        raise LimitError('authority_identity_mismatch')
    auth = dict(aws_access_key_id=frozen.access_key, aws_secret_access_key=frozen.secret_key,
                aws_session_token=frozen.token)
    sts = session.client('sts', endpoint_url='https://sts.ap-southeast-2.amazonaws.com', config=config, **auth)
    try:
        identity = sts.get_caller_identity()
    except (BotoCoreError, ClientError):
        raise LimitError('authority_unavailable') from None
    if identity.get('Account') != '145305170734':
        raise LimitError('authority_identity_mismatch')
    client = session.client('dynamodb', endpoint_url='https://dynamodb.ap-southeast-2.amazonaws.com',
                            config=config, **auth)
    return DynamoRecords(client, table_name)


class DynamoRecords:
    """Low-level SDK adapter. Supply a dedicated, account-bound client/table.

    The runtime factory must set total_max_attempts=1 and pin endpoint/identity.
    A lost transaction response is an unknown outcome, never a retry instruction.
    """
    def __init__(self, client, table_name):
        if not isinstance(table_name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{3,255}', table_name):
            raise LimitError('invalid_authority_table')
        self.client, self.table_name = client, table_name

    @staticmethod
    def key(name):
        return {'pk': 'live#v1', 'sk': name}

    def get(self, name):
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
        from botocore.exceptions import BotoCoreError, ClientError
        serialize, deserialize = TypeSerializer().serialize, TypeDeserializer().deserialize
        try:
            item = self.client.get_item(TableName=self.table_name,
                Key={k: serialize(v) for k, v in self.key(name).items()}, ConsistentRead=True).get('Item')
        except (BotoCoreError, ClientError):
            raise LimitError('authority_unavailable') from None
        return None if item is None else {k: deserialize(v) for k, v in item.items() if k not in {'pk', 'sk'}}

    def commit(self, changes):
        """changes: key -> (old record or None, new record). Never delete authority."""
        from boto3.dynamodb.types import TypeSerializer
        from botocore.exceptions import BotoCoreError, ClientError
        serialize = TypeSerializer().serialize
        actions = []
        for name, (old, new) in changes.items():
            document = {**new, **self.key(name), 'revision': 1 if old is None else int(old['revision']) + 1}
            put = {'TableName': self.table_name, 'Item': {k: serialize(v) for k, v in document.items()}}
            if old is None:
                put['ConditionExpression'] = 'attribute_not_exists(pk)'
            else:
                put.update(ConditionExpression='#rev = :rev',
                    ExpressionAttributeNames={'#rev': 'revision'},
                    ExpressionAttributeValues={':rev': serialize(old['revision'])})
            actions.append({'Put': put})
        try:
            self.client.transact_write_items(TransactItems=actions)
        except ClientError as error:
            code = error.response.get('Error', {}).get('Code')
            raise LimitError('authority_conflict' if code == 'TransactionCanceledException'
                             else 'authority_unavailable') from None
        except BotoCoreError:
            raise LimitError('authority_unavailable') from None

    def list_jobs(self, owner):
        from boto3.dynamodb.types import TypeDeserializer
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            result = self.client.query(TableName=self.table_name, ConsistentRead=True, Limit=100,
                KeyConditionExpression='pk = :pk AND begins_with(sk, :prefix)',
                FilterExpression='#doc.#owner = :owner',
                ExpressionAttributeNames={'#doc': 'document', '#owner': 'owner'},
                ExpressionAttributeValues={':pk': {'S': 'live#v1'}, ':prefix': {'S': 'job#'},
                                           ':owner': {'S': owner}})
        except (BotoCoreError, ClientError):
            raise LimitError('authority_unavailable') from None
        decode = TypeDeserializer().deserialize
        items = [{k: decode(v) for k, v in item.items()} for item in result.get('Items', [])]
        return items, bool(result.get('LastEvaluatedKey'))


class CloudUsageLedger:
    """One shared active slot, immutable request bindings and conservative usage.

    This is the T41 admission foundation, not a deployed workflow or an owner
    authorization route. Only trusted setup may write control authorization.
    """
    def __init__(self, records, *, clock=time.time):
        self.records, self.clock = records, clock

    def _now(self):
        now = self.clock()
        if type(now) not in (int, float) or not math.isfinite(now) or not 0 <= now < SHUTDOWN:
            raise LimitError('job_expired')
        return now

    def _policy(self, job_id=None):
        try:
            return self._read_policy(job_id)
        except LimitError:
            raise
        except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
            raise LimitError('authority_unavailable') from None

    def _read_policy(self, job_id):
        now = self._now()
        control = self.records.get('control')
        if control is None or control.get('enabled') is not True:
            raise LimitError('live_disabled')
        from .cloud_admission import valid_generation
        if (not valid_generation(control['generation']) or not isinstance(control['active'], str)
                or isinstance(control['window_cost'], bool) or control['window_cost'] < 0
                or int(control['window_cost']) != control['window_cost']):
            raise LimitError('authority_unavailable')
        try:
            funding_check(json.loads(control['funding_json']), now)
            if any(isinstance(v, bool) or int(v) != v for v in control['limits'].values()):
                raise ValueError
            limits = LiveLimits(**{k: int(v) for k, v in control['limits'].items()})
            self._limits(limits)
        except (KeyError, ValueError, TypeError, OverflowError):
            raise LimitError('funding_unavailable') from None
        job = None
        if job_id is not None:
            job = self.records.get('job#' + job_id)
            if (job is None or job['state'] != 'running' or job['cancelled']
                    or job['generation'] != control['generation'] or control['active'] != job_id):
                raise LimitError('job_inactive')
            if not job['started_ms'] <= int(now * 1000) < job['deadline_ms']:
                raise LimitError('job_expired')
        return control, limits, job

    @staticmethod
    def _limits(limits):
        baseline = asdict(LiveLimits())
        if type(limits) is not LiveLimits or any(v > baseline[k] for k, v in asdict(limits).items()):
            raise LimitError('invalid_limits')

    def authorize(self, funding, limits=None):
        """Trusted owner setup only; never reachable from queue/model/browser data."""
        limits = LiveLimits() if limits is None else limits
        self._limits(limits)
        funding_check(funding, self._now())
        if limits.daily_microusd > int(funding['remaining_usd'] * 1000000):
            raise LimitError('funding_unavailable')
        old = self.records.get('control')
        if old is not None and old['active']:
            raise LimitError('jobs_active')
        new = {'enabled': True, 'generation': 1 if old is None else int(old['generation']) + 1,
               'active': '', 'window_cost': 0, 'limits': asdict(limits),
               'funding_json': json.dumps(funding, allow_nan=False)}
        self.records.commit({'control': (old, new)})

    def disable(self):
        old = self.records.get('control')
        if old is None:
            raise LimitError('live_disabled')
        # Preserve the active slot, counters and all unsettled calls.
        self.records.commit({'control': (old, {**old, 'enabled': False,
                            'generation': int(old['generation']) + 1})})

    def check(self, job_id):
        return self._policy(job_id)[1]

    def start_job(self, request_key, *, request_digest, document=None):
        if (not isinstance(request_key, str) or not 1 <= len(request_key) <= 256
                or not isinstance(request_digest, str) or not re.fullmatch('[a-f0-9]{64}', request_digest)):
            raise LimitError('invalid_request_key')
        job_id = hashlib.sha256(request_key.encode()).hexdigest()
        old = self.records.get('job#' + job_id)
        if old is not None:
            raise LimitError('request_already_started' if old['request_digest'] == request_digest
                             else 'request_binding_mismatch')
        control, limits, _ = self._policy()
        if control['active']:
            raise LimitError('concurrency_limit')
        now = int(self._now() * 1000)
        job = {'generation': control['generation'], 'request_digest': request_digest,
               'started_ms': now, 'deadline_ms': min(now + limits.job_seconds * 1000, int(SHUTDOWN * 1000)),
               'state': 'running', 'cancelled': False, 'tokens': 0, 'cost': 0,
               'calls': 0, 'tools': 0, 'pending': ''}
        changes = {'control': (control, {**control, 'active': job_id})}
        if document is not None:
            if (not isinstance(document, dict) or set(document) - {'owner', 'conversation_id', 'message', 'operating_generation', 'github_json'}
                    or not {'owner', 'conversation_id', 'message', 'operating_generation'} <= set(document)
                    or not all(isinstance(v, str) for v in document.values())
                    or len(json.dumps(document).encode()) > 32768):
                raise LimitError('invalid_request')
            job.update(document=document, phase='queued')
            changes['outbox#' + job_id] = (None, {'job_id': job_id, 'phase': 'model', 'sequence': 1})
        changes['job#' + job_id] = (None, job)
        self.records.commit(changes)
        return job_id

    def cancel(self, job_id):
        key = 'job#' + job_id
        job = self.records.get(key)
        if job is None or job['state'] != 'running':
            raise LimitError('job_inactive')
        self.records.commit({key: (job, {**job, 'cancelled': True})})

    def finish_job(self, job_id):
        job = self.records.get('job#' + job_id)
        control = self.records.get('control')
        if job is None or job['state'] != 'running' or control is None or control['active'] != job_id:
            raise LimitError('job_inactive')
        if job['pending']:
            raise LimitError('call_unresolved')
        final = {**job, 'state': 'cancelled' if job['cancelled'] else 'closed'}
        if 'document' in job:
            final['phase'] = 'cancelled' if job['cancelled'] else (
                'completed' if job.get('response_status') == 'completed' else 'failed')
        self.records.commit({'control': (control, {**control, 'active': ''}),
                             'job#' + job_id: (job, final)})

    def reserve(self, job_id, request):
        payload = encode_request(request)
        control, limits, job = self._policy(job_id)
        if request.max_output_tokens > limits.output_tokens:
            raise LimitError('output_limit')
        if job['pending']:
            raise LimitError('call_unresolved')
        if job['calls'] >= limits.iterations:
            raise LimitError('iteration_limit')
        inputs = reserve_tokens(payload)
        tokens = inputs + request.max_output_tokens
        cost = cost_microusd(inputs, request.max_output_tokens)
        day = datetime.fromtimestamp(self._now(), timezone.utc).date().isoformat()
        key = 'day#' + day
        old_day = self.records.get(key)
        daily = {'tokens': 0, 'cost': 0} if old_day is None else old_day
        if job['tokens'] + tokens > limits.job_tokens:
            raise LimitError('job_token_limit')
        if daily['tokens'] + tokens > limits.daily_tokens:
            raise LimitError('daily_token_limit')
        if max(daily['cost'], control['window_cost']) + cost > limits.daily_microusd:
            raise LimitError('cost_limit')
        call_id = uuid.uuid4().hex
        call = {'job_id': job_id, 'day': day, 'generation': job['generation'],
                'digest': payload_digest(payload), 'state': 'reserved', 'tokens': tokens,
                'cost': cost, 'usage_source': 'unknown', 'error_code': ''}
        self.records.commit({'control': (control, {**control, 'window_cost': control['window_cost'] + cost}),
            'job#' + job_id: (job, {**job, 'pending': call_id, 'calls': job['calls'] + 1,
                                  'tokens': job['tokens'] + tokens, 'cost': job['cost'] + cost}),
            key: (old_day, {**daily, 'tokens': daily['tokens'] + tokens, 'cost': daily['cost'] + cost}),
            'call#' + call_id: (None, call)})
        return call_id

    def dispatch(self, job_id, call_id, payload):
        control, _, job = self._policy(job_id)
        call = self.records.get('call#' + call_id)
        if (call is None or call['job_id'] != job_id or job['pending'] != call_id
                or call['state'] != 'reserved' or call['digest'] != payload_digest(payload)):
            raise LimitError('dispatch_denied')
        # Including control and job versions closes disable/cancel races.
        self.records.commit({'control': (control, control), 'job#' + job_id: (job, job),
                             'call#' + call_id: (call, {**call, 'state': 'dispatched'})})

    def settle(self, call_id, response=None, error_code=None, *, result_text=None):
        call = self.records.get('call#' + call_id)
        if call is None or call['state'] not in {'reserved', 'dispatched'}:
            raise LimitError('call_already_settled')
        job_id = call['job_id']
        job = self.records.get('job#' + job_id)
        control = self.records.get('control')
        if job is None or control is None or job['pending'] != call_id:
            raise LimitError('call_unresolved')
        safe_code = error_code if error_code in {'disabled', 'timeout', 'rate_limit',
            'unavailable', 'invalid_request', 'invalid_response', 'incomplete'} else 'unavailable'
        if response is None:
            # Before dispatch, no provider received this permit. Keep the charge,
            # but it is safe to release the pending marker. After dispatch a
            # timeout/error has an unknown remote outcome and blocks the slot.
            state = 'aborted' if call['state'] == 'reserved' else 'uncertain'
            new_job = {**job, 'pending': ''} if state == 'aborted' else job
            self.records.commit({'call#' + call_id: (call, {**call, 'state': state, 'error_code': safe_code}),
                                 'job#' + job_id: (job, new_job)})
            return
        from personal_dev_agent.adapters.models.contract import ModelResponse
        if type(response) is not ModelResponse or response.mode != 'live' or call['state'] != 'dispatched':
            raise LimitError('invalid_settlement')
        usage = response.usage
        tokens, cost = call['tokens'], call['cost']
        source = 'conservative_reservation'
        if usage.source == 'reported':
            # Never refund a reservation. Overruns charge actual usage and close
            # admission atomically; retries cannot exploit lower usage reports.
            tokens = max(tokens, usage.total_tokens)
            cost = max(cost, cost_microusd(usage.input_tokens, usage.output_tokens))
            source = 'reported_with_reservation_floor'
        extra_tokens, extra_cost = tokens - call['tokens'], cost - call['cost']
        day_key = 'day#' + call['day']
        daily = self.records.get(day_key)
        if daily is None:
            raise LimitError('authority_unavailable')
        new_control = {**control, 'window_cost': control['window_cost'] + extra_cost}
        if extra_tokens or extra_cost:
            new_control.update(enabled=False, generation=int(control['generation']) + 1)
        new_job = {**job, 'pending': '', 'tokens': job['tokens'] + extra_tokens,
                   'cost': job['cost'] + extra_cost}
        if result_text is not None:
            if not isinstance(result_text, str) or len(result_text.encode()) > 65536:
                raise LimitError('invalid_settlement')
            new_job.update(result_text=result_text, response_status=response.status,
                           usage_source=source)
        self.records.commit({'control': (control, new_control),
            'job#' + job_id: (job, new_job),
            day_key: (daily, {**daily, 'tokens': daily['tokens'] + extra_tokens, 'cost': daily['cost'] + extra_cost}),
            'call#' + call_id: (call, {**call, 'state': 'settled', 'tokens': tokens, 'cost': cost,
                'usage_source': source, 'error_code': '' if error_code is None else safe_code})})
