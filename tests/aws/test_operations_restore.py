from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from deployment.manage_admission import perform, configuration_digest
from personal_dev_agent.live.limits import SHUTDOWN


class RestoreBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.session, self.cf, self.client, self.funding, self.table = (Mock() for _ in range(5))
        clients = {"cloudformation": self.cf, "lambda": self.client, "freetier": self.funding}
        self.session.client.side_effect = lambda name, **kwargs: clients[name]
        self.session.resource.return_value.Table.return_value = self.table
        self.stack = "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-login/1234"
        self.cf.describe_stacks.return_value = {"Stacks": [{"StackStatus": "UPDATE_COMPLETE", "StackId": self.stack,
            "Outputs": [{"OutputKey": "StateTable", "OutputValue": "state"}]}]}
        self.table.get_item.return_value = {"Item": {"enabled": False, "generation": 2}}
        self.funding.get_account_plan_state.return_value = {"accountId": "145305170734", "accountPlanType": "FREE",
            "accountPlanStatus": "ACTIVE", "accountPlanRemainingCredits": {"amount": 200},
            "accountPlanExpirationDate": datetime.fromtimestamp(SHUTDOWN + 86400, timezone.utc)}
        self.client.list_tags.return_value = {"Tags": {"AgentStackId": self.stack}}

    def test_configuration_drift_prevents_any_concurrency_or_admission_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            capture = Path(directory) / "capture.json"
            old = {"Role": "original-role", "CodeSha256": "old-code"}
            capture.write_text(json.dumps({"stack_id": self.stack, "functions": [
                {"arn": "arn:aws:lambda:ap-southeast-2:145305170734:function:personal-dev-agent-login-" + suffix,
                 "configuration_digest": configuration_digest(old), "reserved_concurrency": None}
                for suffix in ("session", "jobs")]}))
            self.client.get_function_configuration.return_value = {**old, "Role": "changed-role"}
            args = SimpleNamespace(operation="restore", expected_generation=2, capture=capture)
            with patch("deployment.manage_admission.time.time", return_value=SHUTDOWN - 1800):
                with self.assertRaisesRegex(RuntimeError, "restore_configuration_drift"):
                    perform(self.session, args)
        self.client.delete_function_concurrency.assert_not_called()
        self.client.put_function_concurrency.assert_not_called()
        self.table.put_item.assert_not_called()

    def test_refresh_cannot_reenable_disabled_admission(self):
        args = SimpleNamespace(operation="refresh")
        with patch("deployment.manage_admission.time.time", return_value=SHUTDOWN - 1800):
            with self.assertRaisesRegex(RuntimeError, "refresh_cannot_enable_admission"):
                perform(self.session, args)
        self.table.put_item.assert_not_called()
