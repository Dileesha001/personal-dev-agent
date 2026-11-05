"""T43 durable development authority, with injected trusted reader/transport.

No AWS resources or runtime route is activated by importing this module.
The model supplies only a bounded patch; owner grants and setup policy are
separate inputs. Unknown launches keep the shared active slot and full reserve.
"""
import hashlib
import json
import re
from decimal import Decimal

from personal_dev_agent.worker.development import DevelopmentError
from personal_dev_agent.worker.docker import _payload, WorkerError
from personal_dev_agent.worker.hosted_development import (encoded, digest, manifest, validate_manifest,
                                                         validate_report, validate_report_binding)
from .limits import LimitError, SHUTDOWN


class HostedDevelopmentJobs:
    def __init__(self, model_jobs, *, artifacts, snapshot, runner, admitted=lambda: False, generation=lambda: '0'):
        self.models, self.ledger = model_jobs, model_jobs.ledger
        self.records, self.owner = self.ledger.records, model_jobs.owner
        self.artifacts, self.snapshot, self.runner = artifacts, snapshot, runner
        self.admitted, self.generation = admitted, generation

    def _read(self, job_id):
        if type(job_id) is not str or not re.fullmatch('[a-f0-9]{64}', job_id):
            raise LimitError('invalid_development_job')
        value = self.records.get('development#' + job_id)
        if value is None or value['owner'] != self.owner:
            raise LimitError('development_job_unavailable')
        return value

    def _policy(self, job=None):
        control, _, _ = self.ledger._policy()
        policy = self.records.get('development-control')
        now = int(self.ledger._now() * 1000)
        if policy is not None:
            # DynamoDB represents numbers as Decimal. Reject booleans/fractions
            # before normalizing, and retain revision equality for the CAS.
            policy = dict(policy)
            for key in ('expires_ms', 'worker_reserve_microusd', 'job_seconds', 'max_jobs',
                        'reserved_microusd', 'jobs', 'window_microusd', 'generation'):
                number = policy.get(key)
                if isinstance(number, Decimal) and number.is_finite() and number == number.to_integral_value():
                    policy[key] = int(number)
        if (self.admitted() is not True or policy is None or policy.get('enabled') is not True
                or policy.get('owner') != self.owner or policy.get('generation') != control['generation']
                or type(policy.get('generation')) is not int
                or policy.get('operating_generation') != self.generation()
                or type(policy.get('expires_ms')) is not int or now >= policy['expires_ms']
                or type(policy.get('worker_reserve_microusd')) is not int
                or not 1 <= policy['worker_reserve_microusd'] <= 1_000_000
                or type(policy.get('job_seconds')) is not int or not 1 <= policy['job_seconds'] <= 900
                or type(policy.get('max_jobs')) is not int or not 1 <= policy['max_jobs'] <= 100
                or type(policy.get('reserved_microusd')) is not int or policy['reserved_microusd'] < 0
                or type(policy.get('jobs')) is not int or policy['jobs'] < 0
                or type(policy.get('window_microusd')) is not int
                or not 1 <= policy['window_microusd'] <= 12_890_000
                or type(policy.get('image_id')) is not str
                or not re.fullmatch('sha256:[a-f0-9]{64}', policy['image_id'])):
            raise LimitError('development_disabled')
        if job is not None and (job['cancelled'] or now >= job['deadline_ms']
                or job['generation'] != control['generation'] or control['active'] != job['id']
                or job['policy_sha256'] != self._policy_digest(policy)):
            raise LimitError('development_dispatch_denied')
        return control, policy

    @staticmethod
    def _policy_digest(policy):
        return digest({k: v for k, v in policy.items() if k not in {'revision', 'jobs', 'reserved_microusd'}})

    def _put_artifact(self, value):
        raw = encoded(value)
        expected = hashlib.sha256(raw).hexdigest()
        reference = self.artifacts.put(raw, sha256=expected)
        self._artifact(reference, expected)
        return reference

    def _artifact(self, reference, expected):
        # A reference includes an immutable object version, never a signed URL.
        if (type(reference) is not dict or set(reference) != {'key', 'version', 'sha256'}
                or reference.get('sha256') != expected or type(reference.get('version')) is not str
                or not reference['version'] or reference['version'] == 'null'
                or type(reference.get('key')) is not str or reference['key'] != 'development/' + expected + '.json'):
            raise LimitError('development_artifact_unbound')
        raw = self.artifacts.read(reference)
        if type(raw) is not bytes or len(raw) > 1_048_576 or hashlib.sha256(raw).hexdigest() != expected:
            raise LimitError('development_artifact_drift')
        value = json.loads(raw)
        if encoded(value) != raw:
            raise LimitError('development_artifact_encoding')
        return value

    def submit(self, *, request_id, parent_job_id, read_paths, write_paths, proposal):
        """Owner ingress explicitly grants these paths; it never accepts source/proof."""
        key = self.models._id(request_id)
        job_id = hashlib.sha256(('development:' + key).encode()).hexdigest()
        binding = digest({'parent': parent_job_id, 'read_paths': read_paths,
                          'write_paths': write_paths, 'proposal': proposal, 'owner': self.owner})
        old = self.records.get('development#' + job_id)
        if old is not None:
            if old['request_digest'] != binding:
                raise LimitError('request_binding_mismatch')
            return self.get(job_id)
        control, policy = self._policy()
        if control['active']:
            raise LimitError('concurrency_limit')
        if (policy['jobs'] >= policy['max_jobs'] or
                policy['reserved_microusd'] + policy['worker_reserve_microusd'] > policy['window_microusd']):
            raise LimitError('development_resource_limit')
        parent = self.models._read(parent_job_id)
        if parent['phase'] != 'completed' or parent['cancelled'] or 'github_json' not in parent['document']:
            raise LimitError('development_parent_unavailable')
        selected = json.loads(parent['document']['github_json'])
        try:
            saved_proposal = json.loads(parent['result_text'])
        except (KeyError, TypeError, ValueError):
            raise LimitError('development_model_proposal_required') from None
        if saved_proposal != proposal:
            raise LimitError('development_model_proposal_drift')
        if (type(read_paths) is not list or type(write_paths) is not list
                or not 1 <= len(read_paths) <= 12 or not 1 <= len(write_paths) <= 12
                or any(type(p) is not str for p in read_paths + write_paths)
                or len(set(read_paths)) != len(read_paths) or len(set(write_paths)) != len(write_paths)
                or selected['path'] not in read_paths):
            raise LimitError('invalid_development_scope')
        try:
            _payload({p: '' for p in read_paths + write_paths}, None, 'stage')
        except WorkerError:
            raise LimitError('invalid_development_scope') from None
        grant = {'selected': selected, 'read_paths': read_paths, 'write_paths': write_paths, 'proposal': proposal}
        if len(encoded(grant)) > 32768:
            raise LimitError('invalid_development_scope')
        now = int(self.ledger._now() * 1000)
        # Recheck external admission after the read; CAS fences policy changes.
        if self.admitted() is not True or self.generation() != policy['operating_generation']:
            raise LimitError('development_disabled')
        job = {'id': job_id, 'owner': self.owner, 'parent': parent_job_id, 'phase': 'queued',
               'request_digest': binding, 'generation': control['generation'],
               'policy_sha256': self._policy_digest(policy), 'image_id': policy['image_id'],
               'grant_json': encoded(grant).decode(), 'cancelled': False,
               'reserved_microusd': policy['worker_reserve_microusd'], 'started_ms': now,
               'deadline_ms': min(now + policy['job_seconds'] * 1000, policy['expires_ms'], int(SHUTDOWN * 1000))}
        self.records.commit({'control': (control, {**control, 'active': job_id}),
            'development-control': (policy, {**policy, 'jobs': policy['jobs'] + 1,
                'reserved_microusd': policy['reserved_microusd'] + policy['worker_reserve_microusd']}),
            'job#' + parent_job_id: (parent, parent), 'development#' + job_id: (None, job),
            'development-outbox#' + job_id: (None, {'job_id': job_id, 'phase': 'development', 'sequence': 1})})
        return self.get(job_id)

    def get(self, job_id):
        job = self._read(job_id)
        result = {'id': job_id, 'parent_job_id': job['parent'], 'status': job['phase'],
                  'cancellation_requested': job['cancelled'], 'reserved_microusd': int(job['reserved_microusd']),
                  'publication': 'not_published', 'cleanup_confirmed': job.get('cleanup_confirmed', False)}
        if 'report' in job:
            result['report'] = self._artifact(job['report'], job['report']['sha256'])
        return result

    def dispatch(self, reference):
        if (type(reference) is not dict or set(reference) != {'job_id', 'phase', 'sequence'}
                or reference['phase'] != 'development' or type(reference['sequence']) is not int or reference['sequence'] != 1):
            raise LimitError('invalid_development_reference')
        job = self._read(reference['job_id'])
        if job['phase'] != 'queued':
            return self.get(job['id'])
        control, policy = self._policy(job)
        # This durable intent is permanent, even after a lost launch response.
        self.records.commit({'control': (control, control), 'development-control': (policy, policy),
            'development#' + job['id']: (job, {**job, 'phase': 'dispatching'})})
        try:
            # Only this private stage has the reader/artifact/worker adapters.
            # The browser API commits references and authority without using any
            # GitHub token, S3 credential or worker-launch permission.
            grant = json.loads(job['grant_json'])
            value = manifest(self.snapshot(grant['selected'], grant['read_paths'], grant['write_paths']),
                             grant['proposal'], read_paths=grant['read_paths'], write_paths=grant['write_paths'])
            if value['revision'] != grant['selected']['revision'] or value['repository'] != grant['selected']['repository']:
                raise LimitError('development_source_drift')
            artifact = self._put_artifact(value)
            current = self._read(job['id'])
            control, policy = self._policy(current)
            self.records.commit({'control': (control, control), 'development-control': (policy, policy),
                'development#' + job['id']: (current, {**current, 'manifest': artifact, 'manifest_sha256': digest(value)})})
            # Runner also owns the existing Ec2Lifecycle exact-template journal.
            # It must recheck cancellation/admission immediately before launch.
            self._policy(self._read(job['id']))
            instance = self.runner.start(job['id'][:32], value, deadline_ms=int(job['deadline_ms']))
            if type(instance) is not str or not re.fullmatch('i-[a-f0-9]{8,32}', instance):
                raise LimitError('development_launch_uncertain')
            current = self._read(job['id'])
            self.records.commit({'development#' + job['id']: (current, {**current, 'instance_id': instance, 'phase': 'worker_running'})})
        except Exception:
            # Never release a possibly running worker or repeat its launch.
            current = self._read(job['id'])
            if current['phase'] == 'dispatching':
                self.records.commit({'development#' + job['id']: (current, {**current, 'phase': 'uncertain'})})
            raise LimitError('development_launch_uncertain') from None
        return self.get(job['id'])

    def observe(self, job_id):
        """Read/reconcile/cleanup remains available after disable or funding expiry."""
        job = self._read(job_id)
        if job['phase'] not in {'dispatching', 'worker_running', 'uncertain'}:
            return self.get(job_id)
        if 'manifest' not in job:
            # No launch is possible before the manifest checkpoint exists.
            # A source-stage failure can be cancelled without an EC2 effect.
            return self.get(job_id)
        # The trusted runner verifies job/client-token/template/stack/payload
        # identity and obtains only versioned host artifacts. No model receipts.
        observation = self.runner.observe(job_id[:32], cancel=job['cancelled'] or not self._allowed(job))
        instance = observation.get('instance_id')
        if (type(instance) is not str or not re.fullmatch('i-[a-f0-9]{8,32}', instance)
                or (job.get('instance_id') is not None and instance != job['instance_id'])
                or observation.get('manifest_sha256') != job['manifest_sha256']):
            raise LimitError('development_worker_identity_mismatch')
        if observation.get('cleanup_confirmed') is not True:
            return self.get(job_id)
        value = self._artifact(job['manifest'], job['manifest_sha256'])
        report = observation.get('report')
        phase = 'cancelled' if job['cancelled'] else 'failed'
        if report is not None:
            try:
                validate_report(report, value, image_id=job['image_id'])
                if not job['cancelled'] and self._allowed(job):
                    phase = 'awaiting_review'
            except DevelopmentError:
                try:
                    validate_report_binding(report, value)
                    # Retain useful bounded logs without treating failed checks
                    # as proof that a patch is ready for publication.
                    report = {**report, 'status': 'failed', 'reason': 'development_checks_unconfirmed'}
                except DevelopmentError:
                    report = {'status': 'failed', 'reason': 'development_proof_binding_mismatch',
                              'manifest_sha256': job['manifest_sha256']}
        artifact = self._put_artifact(report) if report is not None else None
        current = self._read(job_id)
        control = self.records.get('control')
        if current['revision'] != job['revision'] or control['active'] != job_id:
            raise LimitError('authority_conflict')
        changes = {}
        if phase == 'awaiting_review':
            try:
                control, policy = self._policy(current)
                changes['development-control'] = (policy, policy)
            except LimitError:
                phase = 'failed'
        self.records.commit({**changes, 'control': (control, {**control, 'active': ''}),
            'development#' + job_id: (current, {**current, 'phase': phase, 'instance_id': instance,
                'cleanup_confirmed': True, **({'report': artifact} if artifact is not None else {})})})
        return self.get(job_id)

    def _allowed(self, job):
        try:
            self._policy(job)
            return True
        except LimitError:
            return False

    def cancel(self, job_id):
        job = self._read(job_id)
        if job['phase'] in {'queued', 'dispatching', 'worker_running', 'uncertain'}:
            changes = {'development#' + job_id: (job, {**job, 'cancelled': True})}
            if job['phase'] == 'queued' or 'manifest' not in job:
                control = self.records.get('control')
                if control['active'] != job_id:
                    raise LimitError('authority_conflict')
                changes['control'] = (control, {**control, 'active': ''})
                changes['development#' + job_id] = (job, {**job, 'cancelled': True,
                    'phase': 'cancelled', 'cleanup_confirmed': True})
            self.records.commit(changes)
        return self.get(job_id)
