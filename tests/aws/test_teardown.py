import copy
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError, ConnectionClosedError
from deployment.teardown import Teardown, digest, snapshot


class TeardownBoundaryTests(unittest.TestCase):
    def test_stable_rollback_can_be_planned_but_failed_rollback_cannot(self):
        cf = Mock()
        stack = {"StackId": "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/personal-dev-agent-recovery/id",
                 "StackStatus": "UPDATE_ROLLBACK_COMPLETE"}
        cf.describe_stacks.return_value = {"Stacks": [stack]}
        cf.get_template.return_value = {"TemplateBody": {"Resources": {}}}
        cf.get_paginator.return_value.paginate.return_value = [{"StackResourceSummaries": []}]
        self.assertEqual(snapshot(cf, stack["StackId"])["resources"], [])
        stack["StackStatus"] = "UPDATE_ROLLBACK_FAILED"
        with self.assertRaisesRegex(RuntimeError, "not_owned_or_stable"):
            snapshot(cf, stack["StackId"])

    def setUp(self):
        self.runner = object.__new__(Teardown)
        self.runner.clients = {name: Mock() for name in ("cloudformation", "ec2", "s3", "dynamodb", "logs")}
        self.runner.readers = self.runner.clients
        self.plan = {"stack_id": "stack", "resources": [{"type": "AWS::S3::Bucket",
            "retained": True, "physical_id": "owned-bucket", "logical_id": "Assets"}]}
        self.runner.clients["ec2"].describe_instances.return_value = {"Reservations": []}
        self.runner.clients["s3"].list_object_versions.return_value = {}

    def test_nonempty_data_prevents_every_destructive_operation(self):
        self.runner.clients["s3"].list_object_versions.return_value = {"DeleteMarkers": [{"Key": "data"}]}
        with patch("deployment.teardown.snapshot", return_value=self.plan):
            with self.assertRaisesRegex(RuntimeError, "nonempty_retained"):
                self.runner.apply(self.plan)
        self.runner.clients["cloudformation"].delete_stack.assert_not_called()
        self.runner.clients["s3"].delete_bucket.assert_not_called()

    def test_drift_and_active_workers_prevent_deletion(self):
        changed = copy.deepcopy(self.plan)
        changed["resources"][0]["physical_id"] = "other"
        with patch("deployment.teardown.snapshot", return_value=changed):
            with self.assertRaisesRegex(RuntimeError, "plan_drift"):
                self.runner.apply(self.plan)
        self.runner.clients["ec2"].describe_instances.return_value = {"Reservations": [{"Instances": [{"InstanceId": "i-active"}]}]}
        with patch("deployment.teardown.snapshot", return_value=self.plan):
            with self.assertRaisesRegex(RuntimeError, "active_workers"):
                self.runner.apply(self.plan)
        self.runner.clients["cloudformation"].delete_stack.assert_not_called()

    def test_access_denied_is_not_absence(self):
        head = self.runner.clients["s3"].head_bucket
        head.side_effect = ClientError({"Error": {"Code": "403"}}, "HeadBucket")
        self.assertFalse(self.runner.absent(self.plan["resources"][0]))
        head.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadBucket")
        self.assertTrue(self.runner.absent(self.plan["resources"][0]))
        head.side_effect = ConnectionClosedError(endpoint_url="https://example.invalid")
        self.assertFalse(self.runner.absent(self.plan["resources"][0]))

    def test_data_appearing_after_stop_prevents_deletion(self):
        with patch("deployment.teardown.snapshot", return_value=self.plan), patch.object(
                self.runner, "stop") as stop, patch.object(self.runner, "empty", side_effect=[True, False]):
            with self.assertRaisesRegex(RuntimeError, "retained_resource_changed"):
                self.runner.apply(self.plan)
        stop.assert_called_once()
        self.runner.clients["cloudformation"].delete_stack.assert_not_called()

    def test_incomplete_inventory_is_not_empty(self):
        self.runner.clients["s3"].list_object_versions.return_value = {"IsTruncated": True}
        self.assertFalse(self.runner.empty(self.plan["resources"][0]))
        self.runner.clients["ec2"].describe_instances.return_value = {"Reservations": [], "NextToken": "more"}
        with patch("deployment.teardown.snapshot", return_value=self.plan):
            with self.assertRaisesRegex(RuntimeError, "active_workers"):
                self.runner.apply(self.plan)

    def test_approval_digest_binds_physical_resource_and_retention(self):
        changed = copy.deepcopy(self.plan)
        changed["resources"][0]["physical_id"] = "other"
        self.assertNotEqual(digest(self.plan), digest(changed))
        changed = copy.deepcopy(self.plan)
        changed["resources"][0]["retained"] = False
        self.assertNotEqual(digest(self.plan), digest(changed))


if __name__ == "__main__":
    unittest.main()
