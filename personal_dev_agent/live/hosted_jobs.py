"""Owner-bound text-only live jobs; records, not delivery/replay, authorize calls."""
import hashlib
import json
import re
import time
import uuid

from personal_dev_agent.adapters.models.bedrock import BedrockModel, encode_request
from personal_dev_agent.adapters.models.bedrock_transport import BedrockTransport
from personal_dev_agent.adapters.models.contract import Message, ModelRequest, ModelResponse, ProviderError
from personal_dev_agent.state.redaction import SecretRedactor
from .cloud_usage import CloudUsageLedger
from .limits import JobStop, LimitError, Permit, payload_digest


class HostedModelJobs:
    def __init__(self, ledger, *, owner, admitted=lambda: False, send=None, model=None, generation=lambda: '0'):
        if not isinstance(ledger, CloudUsageLedger) or not isinstance(owner, str) or not 1 <= len(owner) <= 128:
            raise LimitError('invalid_owner')
        self.ledger, self.records = ledger, ledger.records
        self.owner = hashlib.sha256(owner.encode()).hexdigest()
        self.admitted, self.send, self.model = admitted, send, model
        self.generation = generation
        self.redactor = SecretRedactor()

    def _id(self, request_id):
        if not isinstance(request_id, str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}', request_id):
            raise LimitError('invalid_request_key')
        return json.dumps([self.owner, request_id], separators=(',', ':'))

    def _read(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch('[a-f0-9]{64}', job_id):
            raise LimitError('invalid_job')
        job = self.records.get('job#' + job_id)
        if job is None or job.get('document', {}).get('owner') != self.owner:
            raise LimitError('job_unavailable')
        return job

    def submit(self, message, *, request_id, conversation_id=None):
        if self.admitted() is not True:
            raise LimitError('live_disabled')
        if (not isinstance(message, str) or not message.strip() or len(message) > 4000
                or (conversation_id is not None and (not isinstance(conversation_id, str)
                    or not re.fullmatch('[a-f0-9]{32}', conversation_id)))):
            raise LimitError('invalid_request')
        request_key = self._id(request_id)
        job_id = hashlib.sha256(request_key.encode()).hexdigest()
        digest = payload_digest({'message': message, 'conversation_id': conversation_id,
                                 'policy': 't41-text-v1', 'owner': self.owner})
        old = self.records.get('job#' + job_id)
        if old is not None:
            if old['request_digest'] != digest:
                raise LimitError('request_binding_mismatch')
            return self.get(job_id)
        self.ledger.start_job(request_key, request_digest=digest,
            document={'owner': self.owner, 'conversation_id': conversation_id or uuid.uuid4().hex,
                      'message': self.redactor.clean(message), 'operating_generation': self.generation()})
        # An uncertain send never loses the committed outbox or grants a new job.
        self.deliver(job_id)
        return self.get(job_id)

    def deliver(self, job_id):
        job = self._read(job_id)
        reference = self.records.get('outbox#' + job_id)
        if reference is None or reference != {**reference, 'job_id': job_id, 'phase': 'model', 'sequence': 1}:
            raise LimitError('outbox_unavailable')
        if job['phase'] == 'queued' and self.send is not None:
            self.send({'job_id': job_id, 'phase': 'model', 'sequence': 1})

    def find(self, request_id):
        return self.get(hashlib.sha256(self._id(request_id).encode()).hexdigest())

    def list(self):
        items, more = self.records.list_jobs(self.owner)
        return {'jobs': [{'id': item['sk'].removeprefix('job#'),
            'conversation_id': item['document']['conversation_id'], 'status': item['phase'],
            'title': item['document']['message'][:80]} for item in items], 'more_available': more}

    def get(self, job_id):
        job = self._read(job_id)
        phase = job['phase']
        status = {'claimed': 'running', 'uncertain': 'interrupted'}.get(phase, phase)
        if status in {'queued', 'running'} and self.ledger.clock() * 1000 >= job['deadline_ms']:
            status = 'interrupted'
        messages = [{'role': 'user', 'content': job['document']['message']}]
        if 'result_text' in job and not job['cancelled']:
            messages.append({'role': 'assistant', 'content': job['result_text']})
        return {'id': job_id, 'conversation_id': job['document']['conversation_id'], 'status': status,
            'cancellable': job['state'] == 'running',
            'snapshot': {'mode': 'live', 'messages': messages, 'cancellation_requested': job['cancelled'],
                         'advisory_only': True},
            'usage': {'reserved_or_measured_units': int(job['tokens']),
                      'reserved_or_measured_microusd': int(job['cost']),
                      'source': job.get('usage_source', 'unknown'), 'calls': int(job['calls'])}}

    def cancel(self, job_id):
        job = self._read(job_id)
        if job['state'] == 'running':
            self.ledger.cancel(job_id)
            if job['phase'] == 'queued':
                self.ledger.finish_job(job_id)
        return self.get(job_id)

    def run(self, reference):
        if (not isinstance(reference, dict) or set(reference) != {'job_id', 'phase', 'sequence'}
                or reference['phase'] != 'model' or type(reference['sequence']) is not int
                or reference['sequence'] != 1):
            raise LimitError('invalid_job_reference')
        job_id = reference['job_id']
        job = self._read(job_id)
        if job['phase'] != 'queued':
            # A completed/claimed/uncertain invocation is never provider authority.
            return self.get(job_id)
        control, limits, job = self.ledger._policy(job_id)
        if (self.admitted() is not True or self.generation() != job['document']['operating_generation']
                or self.ledger.clock() * 1000 >= job['started_ms'] + 60000):
            self.cancel(job_id)
            return self.get(job_id)
        self.records.commit({'control': (control, control),
            'job#' + job_id: (job, {**job, 'phase': 'claimed'})})
        request = ModelRequest((Message('system',
            'Provide a concise advisory answer. No tools are available. Do not claim to have inspected, '
            'changed, tested, deployed or published anything.'),
            Message('user', job['document']['message'])), (), min(1024, limits.output_tokens), 60)
        stop = JobStop(self.ledger, job_id)
        parent = self
        class Cancellation:
            def is_set(self):
                return (parent.admitted() is not True
                        or parent.generation() != job['document']['operating_generation'] or stop.is_set())
        cancellation = Cancellation()
        call_id = None
        try:
            if cancellation.is_set():
                raise LimitError('live_disabled')
            call_id = self.ledger.reserve(job_id, request)
            permit = Permit(self.ledger, job_id, call_id)
            if cancellation.is_set():
                raise LimitError('live_disabled')
            if self.model is None:
                model = BedrockModel(BedrockTransport(enabled=True, cancel=cancellation, admission=permit))
            else:
                permit.dispatch(encode_request(request))
                model = self.model
            response = model.respond(request)
            if type(response) is not ModelResponse or response.mode != 'live' or response.tool_calls:
                raise ProviderError('invalid_response')
            text = self.redactor.clean(response.answer.text) if response.answer is not None else 'Response incomplete.'
            self.ledger.settle(call_id, response, result_text=text)
            call_id = None
            if cancellation.is_set():
                self.ledger.cancel(job_id)
            self.ledger.finish_job(job_id)
        except (LimitError, ProviderError):
            if call_id is not None:
                # An uncertain settlement acknowledgement may already be stored.
                call = self.records.get('call#' + call_id)
                if call is not None and call['state'] in {'reserved', 'dispatched'}:
                    self.ledger.settle(call_id, error_code='unavailable')
            current = self._read(job_id)
            if current['pending']:
                self.records.commit({'job#' + job_id: (current, {**current, 'phase': 'uncertain'})})
            else:
                self.ledger.finish_job(job_id)
        return self.get(job_id)
