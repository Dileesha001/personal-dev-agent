import io
import json
from pathlib import Path
import tempfile
import unittest

from deployment.offline_suite import execute


class CIVerificationTests(unittest.TestCase):
    def run_example(self, outcome):
        class Example(unittest.TestCase):
            def runTest(inner):
                if outcome == "skip":
                    inner.skipTest("missing security prerequisite")
                if outcome in {"failure", "expected_failure"}:
                    inner.fail("regression")
                if outcome == "error":
                    raise RuntimeError("broken fixture")
        if outcome == "expected_failure":
            Example.runTest = unittest.expectedFailure(Example.runTest)
        suite = unittest.TestSuite([] if outcome == "empty" else [Example()])
        with tempfile.TemporaryDirectory() as temporary:
            report = Path(temporary) / "result.json"
            code = execute(suite, report, stream=io.StringIO())
            return code, json.loads(report.read_text())

    def test_success_requires_executed_passing_tests(self):
        code, report = self.run_example("pass")
        self.assertEqual(code, 0)
        self.assertEqual(report["tests_run"], 1)
        self.assertTrue(report["successful"])
        code, report = self.run_example("empty")
        self.assertEqual(code, 1)
        self.assertFalse(report["successful"])

    def test_skipped_security_checks_cannot_make_ci_green(self):
        code, report = self.run_example("skip")
        self.assertEqual(code, 1)
        self.assertEqual(report["skipped"], 1)
        self.assertFalse(report["successful"])

    def test_expected_failure_cannot_hide_an_unmet_baseline(self):
        code, report = self.run_example("expected_failure")
        self.assertEqual(code, 1)
        self.assertEqual(report["expected_failures"], 1)

    def test_failure_and_fixture_error_produce_failed_receipts(self):
        for outcome, field in (("failure", "failures"), ("error", "errors")):
            with self.subTest(outcome=outcome):
                code, report = self.run_example(outcome)
                self.assertEqual(code, 1)
                self.assertEqual(report[field], 1)
                self.assertFalse(report["successful"])
