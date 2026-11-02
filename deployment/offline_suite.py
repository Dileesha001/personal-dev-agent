"""Strict offline unittest execution with a machine-readable result receipt."""
import argparse
import json
from pathlib import Path
import time
import unittest


SUITES = ("tests", "tests/github", "tests/aws", "tests/bedrock")


def execute(suite, report, *, stream=None):
    started = time.monotonic()
    result = unittest.TextTestRunner(verbosity=2, stream=stream).run(suite)
    successful = (result.wasSuccessful() and result.testsRun > 0 and not result.skipped
        and not result.expectedFailures and not result.unexpectedSuccesses)
    record = {"tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
        "skipped": len(result.skipped), "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses), "successful": successful,
        "duration_seconds": round(time.monotonic() - started, 3)}
    report = Path(report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return 0 if successful else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=SUITES, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.discover(args.suite)
    return execute(suite, args.report)


if __name__ == "__main__":
    raise SystemExit(main())
