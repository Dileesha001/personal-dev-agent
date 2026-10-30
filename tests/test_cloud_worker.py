import hashlib
import json
import unittest
from unittest.mock import Mock

from personal_dev_agent.worker.cloud import Ec2Lifecycle, CloudWorkerError

STACK = "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/worker/1234"
JOB = "a" * 32
PAYLOAD = "b" * 64


class CloudWorkerTests(unittest.TestCase):
    def setUp(self):
        self.ec2, self.sts, self.journal = Mock(), Mock(), Mock()
        self.sts.get_caller_identity.return_value = {"Account": "145305170734"}
        binding = hashlib.sha256(json.dumps(["lt-12345678", "1", STACK, PAYLOAD], separators=(",", ":")).encode()).hexdigest()
        self.journal.read.return_value = {"state": "prepared", "binding": binding,
                                          "instance_id": "i-12345678"}
        self.lifecycle = Ec2Lifecycle(self.ec2, self.sts, self.journal,
            template_id="lt-12345678", version="1", stack_id=STACK, admission=lambda: True)

    def test_failed_journal_commit_prevents_launch(self):
        self.journal.claim.side_effect = OSError("unavailable")
        with self.assertRaises(OSError):
            self.lifecycle.launch(JOB, PAYLOAD)
        self.ec2.run_instances.assert_not_called()

    def test_claimed_or_changed_plan_cannot_launch(self):
        self.journal.read.return_value["state"] = "dispatching"
        with self.assertRaises(CloudWorkerError):
            self.lifecycle.launch(JOB, PAYLOAD)
        self.ec2.run_instances.assert_not_called()

    def test_lost_launch_response_is_not_retried(self):
        self.ec2.run_instances.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.lifecycle.launch(JOB, PAYLOAD)
        self.journal.claim.assert_called_once()
        self.ec2.run_instances.assert_called_once()
        self.journal.launched.assert_not_called()

    def test_foreign_instance_is_never_terminated(self):
        self.ec2.describe_instances.return_value = {"Reservations": [{"Instances": [
            {"InstanceId": "i-12345678", "Tags": [], "State": {"Name": "running"}}]}]}
        with self.assertRaises(CloudWorkerError):
            self.lifecycle.cancel(JOB)
        self.ec2.terminate_instances.assert_not_called()

    def test_wrong_account_never_launches(self):
        self.sts.get_caller_identity.return_value = {"Account": "excluded"}
        with self.assertRaises(CloudWorkerError):
            self.lifecycle.launch(JOB, PAYLOAD)
        self.journal.claim.assert_not_called()
        self.ec2.run_instances.assert_not_called()

    def test_inspection_uses_real_aws_immutable_template_tags(self):
        self.journal.read.return_value["payload_sha256"] = PAYLOAD
        instance = {"InstanceId": "i-12345678", "ClientToken": JOB, "State": {"Name": "running"},
            "Tags": [{"Key": key, "Value": value} for key, value in {
                "AgentJobId": JOB, "AgentStackId": STACK, "AgentPayloadSha256": PAYLOAD,
                "aws:ec2launchtemplate:id": "lt-12345678", "aws:ec2launchtemplate:version": "1"}.items()]}
        self.ec2.describe_instances.return_value = {"Reservations": [{"Instances": [instance]}]}
        self.assertEqual(self.lifecycle.inspect(JOB)["InstanceId"], "i-12345678")
        instance["ClientToken"] = "another-request"
        with self.assertRaises(CloudWorkerError):
            self.lifecycle.inspect(JOB)
