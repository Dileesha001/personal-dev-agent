"""T43 authority and proof tests. All transports are offline fixtures."""
import copy
import hashlib
import json
import unittest
import io
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from personal_dev_agent.github.auth import REPOSITORY, REPOSITORY_ID
from personal_dev_agent.live.hosted_development import HostedDevelopmentJobs
from personal_dev_agent.live.hosted_jobs import HostedModelJobs
from personal_dev_agent.live.limits import LimitError
from personal_dev_agent.worker.development import DevelopmentError, content_digest
from personal_dev_agent.worker.docker import WorkerResult
from personal_dev_agent.worker.hosted_development import manifest, digest, run_checks, validate_report
from tests import test_cloud_usage as usage_tests
from tests.test_development import SLUG, FIXED, TEST, REGRESSION
from personal_dev_agent.worker.hosted_transport import DevelopmentArtifacts, CloudDevelopmentRunner


IMAGE = 'sha256:' + 'a' * 64
BASE = 'b' * 40
READ = ['slug.py', 'tests/test_slug.py']
SNAPSHOT = {'repository': REPOSITORY, 'repository_id': REPOSITORY_ID, 'revision': BASE,
            'files': {'slug.py': SLUG, 'tests/test_slug.py': TEST}}
PROPOSAL = {'edits': [{'path': 'slug.py', 'expected_sha256': content_digest(SLUG), 'content': FIXED}],
            'regression_edits': [{'path': 'tests/test_slug.py', 'expected_sha256': content_digest(TEST), 'content': REGRESSION}]}


class Artifacts:
    def __init__(self):
        self.objects = {}

    def put(self, raw, *, sha256):
        reference = {'key': 'development/' + sha256 + '.json', 'version': 'immutable-v1', 'sha256': sha256}
        self.objects[sha256] = raw
        return reference

    def read(self, reference):
        return self.objects[reference['sha256']]


class Checks:
    def __init__(self):
        self.calls = []
        self.change = lambda receipt: receipt

    def run_checks(self, files, *, cancel):
        self.calls.append(copy.deepcopy(files))
        index = len(self.calls)
        return self.change(WorkerResult('failed' if index == 2 else 'completed', 1 if index == 2 else 0,
            '', 'Ran 2 tests in 0.001s\n', 'container-' + str(index), IMAGE, True, files_json=json.dumps(files)))


class ManifestTests(unittest.TestCase):
    def value(self, snapshot=None, proposal=None):
        return manifest(snapshot or SNAPSHOT, proposal or PROPOSAL, read_paths=READ, write_paths=READ)

    def report(self):
        return run_checks(self.value(), Checks(), cancel=Mock(is_set=lambda: False))

    def test_three_independent_phases_bind_exact_source_and_diff(self):
        worker = Checks()
        report = run_checks(self.value(), worker, cancel=Mock(is_set=lambda: False))
        self.assertEqual(report['status'], 'checked')
        self.assertEqual(worker.calls[0]['slug.py'], SLUG)
        self.assertEqual(worker.calls[1]['tests/test_slug.py'], REGRESSION)
        self.assertEqual(worker.calls[2]['slug.py'], FIXED)
        self.assertEqual(validate_report(report, self.value(), image_id=IMAGE), report)
        self.assertIn('-    return text.lower()', report['diff'])

    def test_proposal_cannot_supply_authority_or_delete_source(self):
        for change in ({'role': 'admin'}, {'command': ['sh']}, {'repository': 'foreign/repo'}):
            with self.subTest(change=change), self.assertRaises(DevelopmentError):
                self.value(proposal={**PROPOSAL, **change})
        value = copy.deepcopy(PROPOSAL)
        value['edits'][0]['content'] = None
        with self.assertRaises(DevelopmentError):
            self.value(proposal=value)

    def test_stale_patch_and_excluded_repository_are_denied(self):
        value = copy.deepcopy(PROPOSAL)
        value['edits'][0]['expected_sha256'] = '0' * 64
        with self.assertRaisesRegex(DevelopmentError, 'stale_edit'):
            self.value(proposal=value)
        for change in ({'repository': 'other/repo'}, {'repository_id': 1}, {'revision': 'main'}):
            with self.subTest(change=change), self.assertRaises(DevelopmentError):
                self.value(snapshot={**SNAPSHOT, **change})

    def test_regression_tests_cannot_be_overwritten_by_fix(self):
        value = copy.deepcopy(PROPOSAL)
        value['edits'].append({'path': 'tests/test_slug.py', 'expected_sha256': content_digest(REGRESSION), 'content': REGRESSION + '\n# hide failure\n'})
        with self.assertRaisesRegex(DevelopmentError, 'regression_tests_must_be_preserved'):
            self.value(proposal=value)

    def test_manifest_tampering_rejected_before_container_call(self):
        value = self.value()
        value['final']['slug.py'] = 'unexpected'
        worker = Checks()
        with self.assertRaises(DevelopmentError):
            run_checks(value, worker, cancel=Mock(is_set=lambda: False))
        self.assertFalse(worker.calls)

    def test_mutated_workspace_or_missing_cleanup_stops_checks(self):
        from dataclasses import replace
        for change in ({'files_json': '{}'}, {'cleanup_confirmed': False}, {'artifact_error': 'rejected'}, {'stderr': 'Ran 0 tests in 0s\n'}):
            worker = Checks()
            worker.change = lambda receipt: replace(receipt, **change)
            report = run_checks(self.value(), worker, cancel=Mock(is_set=lambda: False))
            self.assertEqual(report['status'], 'failed')
            self.assertEqual(len(worker.calls), 1)

    def test_forged_receipts_do_not_establish_proof(self):
        for field, value in [('image_id', 'sha256:' + 'f' * 64), ('cleanup_confirmed', False),
                             ('files_match', False), ('reported_test_count', True), ('exit_code', False),
                             ('source_sha256', 'f' * 64)]:
            report = self.report()
            report['checks'][0][field] = value
            with self.subTest(field=field), self.assertRaises(DevelopmentError):
                validate_report(report, self.value(), image_id=IMAGE)

    def test_duplicate_container_or_changed_patch_rejected(self):
        report = self.report()
        report['checks'][1]['container_name'] = report['checks'][0]['container_name']
        with self.assertRaises(DevelopmentError):
            validate_report(report, self.value(), image_id=IMAGE)
        report = self.report()
        report['diff'] += 'untrusted'
        with self.assertRaises(DevelopmentError):
            validate_report(report, self.value(), image_id=IMAGE)


class HostedDevelopmentTests(unittest.TestCase):
    def setUp(self):
        self.fixture = usage_tests.CloudUsageTests()
        self.fixture.setUp()
        self.records = self.fixture.records
        self.models = HostedModelJobs(self.fixture.ledger, owner='owner', admitted=lambda: True)
        self.parent = 'c' * 64
        self.records.commit({'job#' + self.parent: (None, {'phase': 'completed', 'cancelled': False, 'result_text': json.dumps(PROPOSAL),
            'document': {'owner': self.models.owner, 'github_json': json.dumps({'repository': REPOSITORY, 'revision': BASE, 'path': 'slug.py'})}})})
        self.policy = {'enabled': True, 'owner': self.models.owner, 'generation': 1, 'operating_generation': '0',
            'expires_ms': (self.fixture.now + 800) * 1000, 'worker_reserve_microusd': 10000,
            'window_microusd': 20000, 'reserved_microusd': 0, 'jobs': 0, 'max_jobs': 2,
            'job_seconds': 600, 'image_id': IMAGE}
        self.records.commit({'development-control': (None, self.policy)})
        self.artifacts = Artifacts()
        self.runner = Mock()
        self.runner.start.return_value = 'i-' + '1' * 17
        self.reader = Mock(return_value=copy.deepcopy(SNAPSHOT))
        self.service = HostedDevelopmentJobs(self.models, artifacts=self.artifacts, snapshot=self.reader,
                                             runner=self.runner, admitted=lambda: True)

    def submit(self, request_id='request'):
        return self.service.submit(request_id=request_id, parent_job_id=self.parent,
                                   read_paths=READ, write_paths=READ, proposal=PROPOSAL)

    def dispatch(self):
        job = self.submit()
        return self.service.dispatch({'job_id': job['id'], 'phase': 'development', 'sequence': 1})

    def observation(self, job, cleanup=True):
        value = self.service._artifact(self.service._read(job['id'])['manifest'], self.service._read(job['id'])['manifest_sha256'])
        return {'instance_id': self.runner.start.return_value, 'manifest_sha256': digest(value),
                'cleanup_confirmed': cleanup, 'report': run_checks(value, Checks(), cancel=Mock(is_set=lambda: False))}

    def test_request_outbox_and_shared_reserve_are_atomic_and_idempotent(self):
        job = self.submit()
        self.assertEqual(self.submit(), job)
        self.assertEqual(self.records.get('control')['active'], job['id'])
        self.assertEqual(self.records.get('development-control')['jobs'], 1)
        self.assertIsNotNone(self.records.get('development-outbox#' + job['id']))
        self.reader.assert_not_called()
        with self.assertRaisesRegex(LimitError, 'concurrency_limit'):
            self.models.submit('message', request_id='chat')

    def test_competing_requests_reserve_only_one_worker(self):
        def submit(index):
            try:
                return self.submit(str(index))
            except LimitError:
                return None
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(submit, range(4)))
        self.assertEqual(sum(item is not None for item in results), 1)
        self.assertEqual(self.records.get('development-control')['jobs'], 1)

    def test_lost_launch_response_never_repeats_or_refunds(self):
        self.runner.start.side_effect = TimeoutError()
        with self.assertRaisesRegex(LimitError, 'development_launch_uncertain'):
            self.dispatch()
        job = self.submit()
        self.assertEqual(job['status'], 'uncertain')
        self.service.dispatch({'job_id': job['id'], 'phase': 'development', 'sequence': 1})
        self.runner.start.assert_called_once()
        self.assertEqual(self.records.get('control')['active'], job['id'])
        self.assertEqual(self.records.get('development-control')['reserved_microusd'], 10000)

    def test_cleanup_is_required_before_review_and_slot_release(self):
        job = self.dispatch()
        self.runner.observe.return_value = self.observation(job, cleanup=False)
        self.assertEqual(self.service.observe(job['id'])['status'], 'worker_running')
        self.assertEqual(self.records.get('control')['active'], job['id'])
        self.runner.observe.return_value['cleanup_confirmed'] = True
        result = self.service.observe(job['id'])
        self.assertEqual(result['status'], 'awaiting_review')
        self.assertTrue(result['cleanup_confirmed'])
        self.assertEqual(self.records.get('control')['active'], '')
        self.assertEqual(result, self.service.get(job['id']))
        self.assertEqual(self.records.get('development-control')['reserved_microusd'], 10000)

    def test_wrong_instance_does_not_release_active_slot(self):
        job = self.dispatch()
        observation = self.observation(job)
        observation['instance_id'] = 'i-' + '2' * 17
        self.runner.observe.return_value = observation
        with self.assertRaisesRegex(LimitError, 'development_worker_identity_mismatch'):
            self.service.observe(job['id'])
        self.assertEqual(self.records.get('control')['active'], job['id'])

    def test_failed_checks_and_funding_expiry_cannot_offer_review(self):
        for reason in ('checks', 'funding'):
            self.setUp()
            job = self.dispatch()
            observation = self.observation(job)
            if reason == 'checks':
                observation['report']['checks'][2]['exit_code'] = 1
            else:
                self.fixture.now += 901
            self.runner.observe.return_value = observation
            result = self.service.observe(job['id'])
            self.assertEqual(result['status'], 'failed')
            self.assertTrue(result['cleanup_confirmed'])

    def test_cancel_before_dispatch_and_during_worker(self):
        job = self.submit()
        self.service.cancel(job['id'])
        self.service.dispatch({'job_id': job['id'], 'phase': 'development', 'sequence': 1})
        self.runner.start.assert_not_called()
        self.setUp()
        job = self.dispatch()
        self.service.cancel(job['id'])
        self.runner.observe.return_value = self.observation(job)
        result = self.service.observe(job['id'])
        self.assertEqual(result['status'], 'cancelled')
        self.assertTrue(self.runner.observe.call_args.kwargs['cancel'])

    def test_foreign_owner_source_drift_and_mutated_artifact_denied(self):
        self.reader.return_value['revision'] = 'f' * 40
        with self.assertRaisesRegex(LimitError, 'development_launch_uncertain'):
            self.dispatch()
        self.runner.start.assert_not_called()
        self.setUp()
        job = self.submit()
        self.service.owner = 'foreign'
        with self.assertRaisesRegex(LimitError, 'development_job_unavailable'):
            self.service.get(job['id'])
        self.service.owner = self.models.owner
        original_put = self.artifacts.put
        def corrupt(raw, **kwargs):
            reference = original_put(raw, **kwargs)
            self.artifacts.objects[reference['sha256']] = b'{}'
            return reference
        self.artifacts.put = corrupt
        with self.assertRaisesRegex(LimitError, 'development_launch_uncertain'):
            self.service.dispatch({'job_id': job['id'], 'phase': 'development', 'sequence': 1})
        self.runner.start.assert_not_called()

    def test_disabled_default_resource_limit_and_stale_generation(self):
        self.service.admitted = lambda: False
        with self.assertRaisesRegex(LimitError, 'development_disabled'):
            self.submit()
        self.service.admitted = lambda: True
        policy = self.records.get('development-control')
        self.records.commit({'development-control': (policy, {**policy, 'reserved_microusd': 20000})})
        with self.assertRaisesRegex(LimitError, 'development_resource_limit'):
            self.submit()

    def test_saved_model_proposal_is_immutable(self):
        parent = self.records.get('job#' + self.parent)
        self.records.commit({'job#' + self.parent: (parent, {**parent, 'result_text': 'advisory text only'})})
        with self.assertRaisesRegex(LimitError, 'development_model_proposal_required'):
            self.submit()
        self.reader.assert_not_called()
        parent = self.records.get('job#' + self.parent)
        self.records.commit({'job#' + self.parent: (parent, {**parent, 'result_text': '{}'})})
        with self.assertRaisesRegex(LimitError, 'development_model_proposal_drift'):
            self.submit()

    def test_dynamodb_decimal_policy_and_job_reopen(self):
        from decimal import Decimal
        policy = self.records.get('development-control')
        numeric = {k: Decimal(v) if type(v) is int else v for k, v in policy.items()}
        self.records.commit({'development-control': (policy, numeric)})
        job = self.dispatch()
        self.runner.observe.return_value = self.observation(job)
        self.assertEqual(self.service.observe(job['id'])['status'], 'awaiting_review')

    def test_expiry_during_source_read_prevents_launch_and_retains_reserve(self):
        def delayed(*args):
            self.fixture.now += 901
            return copy.deepcopy(SNAPSHOT)
        self.reader.side_effect = delayed
        with self.assertRaises(LimitError):
            self.dispatch()
        job = self.submit()
        self.assertEqual(self.records.get('control')['active'], job['id'])
        self.assertEqual(self.records.get('development-control')['jobs'], 1)
        self.runner.start.assert_not_called()
        self.service.cancel(job['id'])
        self.assertEqual(self.records.get('control')['active'], '')

    def test_cancellation_during_source_read_fences_the_late_stage(self):
        job = self.submit()
        def cancelled(*args):
            self.service.cancel(job['id'])
            return copy.deepcopy(SNAPSHOT)
        self.reader.side_effect = cancelled
        with self.assertRaises(LimitError):
            self.service.dispatch({'job_id': job['id'], 'phase': 'development', 'sequence': 1})
        self.runner.start.assert_not_called()
        self.assertEqual(self.service.get(job['id'])['status'], 'cancelled')
        self.assertEqual(self.records.get('control')['active'], '')


class DevelopmentReadTests(unittest.TestCase):
    def reader(self):
        from tests.test_hosted_github import broker, API
        value, token = broker(API())
        reader = Mock()
        tree_sha = 'e' * 40
        reader._get.side_effect = [{'sha': BASE, 'tree': {'sha': tree_sha}},
            {'sha': tree_sha, 'truncated': False, 'tree': [
                {'path': p, 'type': 'blob', 'mode': '100644', 'sha': 'd' * 40} for p in READ]}]
        def read(path, revision):
            text = SNAPSHOT['files'][path]
            return {'data': {'path': path, 'revision': revision, 'blob_sha': 'd' * 40,
                             'text': text, 'sha256': content_digest(text)}}
        reader.read_file.side_effect = read
        return value, token, reader

    def test_pinned_multiple_files_revoke_before_return(self):
        from personal_dev_agent.github.development_reads import inspect_snapshot
        value, token, reader = self.reader()
        with patch('personal_dev_agent.github.development_reads.TokenReader', return_value=reader):
            result = inspect_snapshot({'repository': REPOSITORY, 'revision': BASE, 'path': 'slug.py'}, READ, READ, value)
        self.assertEqual(result, SNAPSHOT)
        self.assertIsNone(token.token)

    def test_truncated_tree_and_unselected_existing_edit_are_denied(self):
        from personal_dev_agent.github.development_reads import inspect_snapshot
        from personal_dev_agent.github.auth import GitHubError
        for failure in ('truncated', 'unselected'):
            value, token, reader = self.reader()
            tree = {'sha': 'e' * 40, 'truncated': failure == 'truncated', 'tree':
                [{'path': p, 'type': 'blob', 'mode': '100644', 'sha': 'd' * 40} for p in READ + ['existing.py']]}
            reader._get.side_effect = [{'sha': BASE, 'tree': {'sha': 'e' * 40}}, tree]
            with patch('personal_dev_agent.github.development_reads.TokenReader', return_value=reader), self.assertRaises(GitHubError):
                inspect_snapshot({'repository': REPOSITORY, 'revision': BASE, 'path': 'slug.py'}, READ, READ + ['existing.py'], value)
            self.assertIsNone(token.token)
            reader.read_file.assert_not_called()

    def test_redacted_source_cannot_be_used_as_original_bytes(self):
        from personal_dev_agent.github.development_reads import inspect_snapshot
        from personal_dev_agent.github.auth import GitHubError
        value, token, reader = self.reader()
        reader.read_file.side_effect = None
        reader.read_file.return_value = {'data': {'path': 'slug.py', 'revision': BASE, 'blob_sha': 'd' * 40,
                                                 'text': '[REDACTED]', 'sha256': content_digest(SLUG)}}
        with patch('personal_dev_agent.github.development_reads.TokenReader', return_value=reader), self.assertRaises(GitHubError):
            inspect_snapshot({'repository': REPOSITORY, 'revision': BASE, 'path': 'slug.py'}, READ, READ, value)
        self.assertIsNone(token.token)


class TransportTests(unittest.TestCase):
    def test_artifact_reads_are_version_pinned_and_digest_checked(self):
        s3 = Mock()
        store = DevelopmentArtifacts(s3, bucket='personal-dev-agent-worker-test')
        raw = b'{}'
        sha = hashlib.sha256(raw).hexdigest()
        s3.put_object.return_value = {'VersionId': 'v1'}
        ref = store.put(raw, sha256=sha)
        s3.get_object.return_value = {'VersionId': 'v1', 'Body': io.BytesIO(raw)}
        self.assertEqual(store.read(ref), raw)
        self.assertEqual(s3.get_object.call_args.kwargs['VersionId'], 'v1')
        self.assertEqual(s3.get_object.call_args.kwargs['ExpectedBucketOwner'], '145305170734')
        s3.get_object.return_value = {'VersionId': 'v2', 'Body': io.BytesIO(raw)}
        with self.assertRaisesRegex(LimitError, 'development_artifact_drift'):
            store.read(ref)

    def test_unversioned_artifact_denied(self):
        s3 = Mock()
        store = DevelopmentArtifacts(s3, bucket='personal-dev-agent-worker-test')
        s3.put_object.return_value = {}
        with self.assertRaisesRegex(LimitError, 'development_artifact_version_missing'):
            store.put(b'{}', sha256=hashlib.sha256(b'{}').hexdigest())

    def test_transport_seals_deadline_and_prepares_before_launch(self):
        from personal_dev_agent.worker.cloud import Ec2Lifecycle
        lifecycle, s3 = Mock(spec=Ec2Lifecycle), Mock()
        lifecycle.journal = Mock()
        s3.put_object.return_value = {'VersionId': 'v1'}
        runner = CloudDevelopmentRunner(lifecycle, s3, bucket='personal-dev-agent-worker-test', allowed=lambda job_id: True)
        value = manifest(SNAPSHOT, PROPOSAL, read_paths=READ, write_paths=READ)
        runner.start('a' * 32, value, deadline_ms=1793707800000)
        payload = json.loads(s3.put_object.call_args.kwargs['Body'])
        self.assertEqual(payload['manifest'], value)
        self.assertEqual(payload['deadline_ms'], 1793707800000)
        self.assertEqual(s3.put_object.call_args.kwargs['IfNoneMatch'], '*')
        lifecycle.journal.prepare.assert_called_once()
        lifecycle.launch.assert_called_once()

    def test_transport_default_denies_before_upload_or_launch(self):
        from personal_dev_agent.worker.cloud import Ec2Lifecycle, CloudWorkerError
        lifecycle, s3 = Mock(spec=Ec2Lifecycle), Mock()
        runner = CloudDevelopmentRunner(lifecycle, s3, bucket='personal-dev-agent-worker-test')
        with self.assertRaisesRegex(CloudWorkerError, 'worker_admission_denied'):
            runner.start('a' * 32, {}, deadline_ms=1)
        s3.put_object.assert_not_called()
        lifecycle.launch.assert_not_called()

    def test_malformed_receipt_cannot_prevent_exact_host_cleanup(self):
        from personal_dev_agent.worker.cloud import Ec2Lifecycle, CloudWorkerError
        lifecycle, s3 = Mock(spec=Ec2Lifecycle), Mock()
        value = manifest(SNAPSHOT, PROPOSAL, read_paths=READ, write_paths=READ)
        raw = json.dumps({'manifest': value}).encode()
        lifecycle._job.return_value = {'instance_id': 'i-' + '1' * 17, 'payload_sha256': hashlib.sha256(raw).hexdigest()}
        lifecycle.inspect.return_value = {'InstanceId': 'i-' + '1' * 17, 'State': {'Name': 'running'}}
        lifecycle.cancel.return_value = {'termination_confirmed': True}
        s3.get_object.side_effect = [
            {'VersionId': 'input-v1', 'Body': io.BytesIO(raw)},
            {'VersionId': 'receipt-v1', 'Body': io.BytesIO(b'{"job_id":"foreign"}')}]
        runner = CloudDevelopmentRunner(lifecycle, s3, bucket='personal-dev-agent-worker-test')
        with self.assertRaisesRegex(CloudWorkerError, 'worker_receipt_identity_mismatch'):
            runner.observe('a' * 32, cancel=False)
        lifecycle.cancel.assert_called_once_with('a' * 32)


class DevelopmentApiTests(unittest.TestCase):
    def setUp(self):
        from tests.test_live_api import LiveApiTests
        self.api = LiveApiTests()
        self.api.setUp()
        self.fixture = HostedDevelopmentTests()
        self.fixture.setUp()
        self.api.router.development_jobs = self.fixture.service

    def test_owner_can_submit_reconnect_and_cancel(self):
        body = {'request_id': 'browser', 'parent_job_id': self.fixture.parent,
                'read_paths': READ, 'write_paths': READ, 'proposal': PROPOSAL}
        status, job = self.api.call('POST', '/api/development/jobs', body)
        self.assertEqual(status, 202)
        path = '/api/development/jobs/' + job['id']
        self.assertEqual(self.api.call('GET', path), (200, job))
        self.assertEqual(self.api.call('POST', path + '/cancel')[1]['status'], 'cancelled')

    def test_auth_and_disabled_runtime_deny_before_source_read(self):
        self.assertEqual(self.api.call('POST', '/api/development/jobs', {}, authenticated=False)[0], 401)
        self.api.router.development_jobs = None
        self.assertEqual(self.api.call('POST', '/api/development/jobs', {})[0], 503)
        self.fixture.reader.assert_not_called()

    def test_client_cannot_supply_source_credentials_or_worker_proof(self):
        body = {'request_id': 'browser', 'parent_job_id': self.fixture.parent,
                'read_paths': READ, 'write_paths': READ, 'proposal': PROPOSAL}
        for key in ('files', 'role_arn', 'instance_id', 'receipt', 'owner', 'limits'):
            with self.subTest(key=key):
                self.assertEqual(self.api.call('POST', '/api/development/jobs', {**body, key: 'override'})[0], 400)
        self.fixture.reader.assert_not_called()
