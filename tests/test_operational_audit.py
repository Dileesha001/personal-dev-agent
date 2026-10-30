import json
import unittest
from unittest.mock import Mock

from personal_dev_agent.live.audit import emit_event
from personal_dev_agent.state.redaction import SecretRedactor


class OperationalAuditTests(unittest.TestCase):
    def test_secret_redaction_and_newline_framing(self):
        logger = Mock()
        emit_event("job_failed", {"password": "private", "message": "line\nbearer abc"},
                   logger=logger, redactor=SecretRedactor({}))
        encoded = logger.warning.call_args.args[0]
        self.assertNotIn("\n", encoded)
        self.assertNotIn("private", encoded)
        self.assertNotIn("bearer abc", encoded.lower())
        self.assertEqual(json.loads(encoded)["event"], "job_failed")

    def test_invalid_or_oversized_events_never_reach_sink(self):
        logger = Mock()
        for event, fields in (("injected\nevent", {}), ("job_failed", {"message": "x" * 20000})):
            with self.assertRaises(ValueError):
                emit_event(event, fields, logger=logger)
        logger.warning.assert_not_called()
