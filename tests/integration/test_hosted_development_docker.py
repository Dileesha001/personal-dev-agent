"""Explicit T43 local Docker integration; not hosted/GitHub acceptance."""
import copy
import json
import os
import threading
import unittest

from personal_dev_agent.worker.development import content_digest, DevelopmentError
from personal_dev_agent.worker.docker import DockerWorker, WorkerLimits
from personal_dev_agent.worker.hosted_development import manifest, run_checks, validate_report
from tests.test_hosted_development import SNAPSHOT, PROPOSAL
from tests.test_development import TEST, REGRESSION


ISOLATION = '''
class Isolation(unittest.TestCase):
 def test_isolation(self):
  import os, socket
  from pathlib import Path
  self.assertEqual(os.getuid(), 10001)
  self.assertFalse(any(k.startswith('AWS_') for k in os.environ))
  self.assertFalse(Path('/var/run/docker.sock').exists())
  self.assertFalse(Path('/opt/agent/input.json').exists())
  with self.assertRaises(OSError):
   socket.create_connection(('169.254.169.254', 80), timeout=0.2)
'''


class HostedDevelopmentDockerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = os.environ['PDA_TEST_WORKER_IMAGE']
        cls.worker = DockerWorker(cls.image, limits=WorkerLimits(timeout_seconds=15))
        cls.worker._preflight()

    def value(self, unexpected_write=False):
        snapshot, proposal = copy.deepcopy(SNAPSHOT), copy.deepcopy(PROPOSAL)
        original = TEST + ISOLATION
        snapshot['files']['tests/test_slug.py'] = original
        proposal['regression_edits'][0].update(expected_sha256=content_digest(original),
                                              content=original + REGRESSION[len(TEST):])
        if unexpected_write:
            proposal['edits'][0]['content'] += "\nfrom pathlib import Path\nPath('unexpected.txt').write_text('unapproved')\n"
        return manifest(snapshot, proposal, read_paths=list(snapshot['files']), write_paths=list(snapshot['files']))

    def assert_cleaned(self, report):
        for check in report['checks']:
            self.assertTrue(check['cleanup_confirmed'])
            remaining = self.worker._command('container', 'ls', '--all', '--filter',
                'name=^/' + check['container_name'] + '$', '--format', '{{.ID}}')
            self.assertEqual(remaining.strip(), b'')

    def test_real_baseline_regression_fix_and_isolation(self):
        value = self.value()
        report = run_checks(value, self.worker, cancel=threading.Event())
        self.assertEqual(report['status'], 'checked', report)
        validate_report(report, value, image_id=self.image)
        self.assertEqual([c['exit_code'] for c in report['checks']], [0, 1, 0])
        self.assertEqual([c['reported_test_count'] for c in report['checks']], [2, 3, 3])
        self.assert_cleaned(report)

    def test_real_unexpected_write_blocks_proof_after_passing_tests(self):
        value = self.value(unexpected_write=True)
        report = run_checks(value, self.worker, cancel=threading.Event())
        self.assertEqual(report['status'], 'failed', report)
        self.assertEqual(report['reason'], 'final_checks_unconfirmed')
        self.assertEqual(report['checks'][-1]['exit_code'], 0)
        self.assertFalse(report['checks'][-1]['files_match'])
        with self.assertRaises(DevelopmentError):
            validate_report(report, value, image_id=self.image)
        self.assert_cleaned(report)
