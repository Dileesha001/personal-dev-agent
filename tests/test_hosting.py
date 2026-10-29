"""Offline deployment boundary checks, not a substitute for hosted acceptance."""
import json
from pathlib import Path
import unittest

from deployment.hosting import template


class HostingTests(unittest.TestCase):
    def test_checked_in_template_matches_generator(self):
        path = Path(__file__).resolve().parents[1] / "deployment/hosting.foundation.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), template())

    def test_wrong_account_and_region_cannot_create_resources(self):
        document = template()
        self.assertEqual(document["Conditions"]["AgentEnvironment"], {"Fn::And": [
            {"Fn::Equals": [{"Ref": "AWS::AccountId"}, "145305170734"]},
            {"Fn::Equals": [{"Ref": "AWS::Region"}, "ap-southeast-2"]}]})
        for resource in document["Resources"].values():
            self.assertEqual(resource["Condition"], "AgentEnvironment")

    def test_no_execution_or_public_frontend_before_integration(self):
        resources = template()["Resources"]
        self.assertFalse(resources["Distribution"]["Properties"]["DistributionConfig"]["Enabled"])
        kinds = {item["Type"] for item in resources.values()}
        self.assertFalse(kinds & {"AWS::Lambda::Function", "AWS::Lambda::EventSourceMapping",
            "AWS::ECS::Service", "AWS::IAM::Role"})
        pool = resources["OwnerPool"]["Properties"]
        self.assertTrue(pool["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"])
        self.assertEqual(pool["MfaConfiguration"], "ON")

    def test_data_retained_and_bucket_private(self):
        resources = template()["Resources"]
        for name in ("Frontend", "Conversations", "Jobs", "FailedJobs", "OwnerPool"):
            self.assertEqual(resources[name]["DeletionPolicy"], "Retain")
            self.assertEqual(resources[name]["UpdateReplacePolicy"], "Retain")
        bucket = resources["Frontend"]["Properties"]
        self.assertTrue(all(bucket["PublicAccessBlockConfiguration"].values()))
        self.assertNotIn("WebsiteConfiguration", bucket)


if __name__ == "__main__":
    unittest.main()
