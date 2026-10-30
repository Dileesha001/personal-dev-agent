import unittest

from deployment.application import template


class ApplicationDeploymentTests(unittest.TestCase):
    def test_deployed_login_identity_is_preserved_and_jobs_are_bounded(self):
        doc = template()
        resources = doc["Resources"]
        self.assertEqual(resources["OwnerPool"]["Properties"]["MfaConfiguration"], "ON")
        self.assertEqual(resources["Delivery"]["Properties"]["BatchSize"], 1)
        self.assertEqual(resources["Delivery"]["Properties"]["ScalingConfig"]["MaximumConcurrency"], 2)
        self.assertGreaterEqual(resources["Jobs"]["Properties"]["VisibilityTimeout"],
                                6 * resources["Consumer"]["Properties"]["Timeout"])
        self.assertEqual(resources["State"]["DeletionPolicy"], "Retain")
        self.assertEqual(resources["Session"]["Properties"]["Code"]["S3ObjectVersion"], {"Ref": "CodeVersion"})

    def test_runtime_roles_have_no_model_or_publication_capabilities(self):
        resources = template()["Resources"]
        for name in ("Boundary", "ConsumerBoundary"):
            policy = resources[name]["Properties"]["PolicyDocument"]
            for statement in policy["Statement"]:
                actions = statement["Action"]
                actions = [actions] if isinstance(actions, str) else actions
                for action in actions:
                    self.assertNotIn(action.split(":")[0], {"bedrock", "iam", "ec2", "ecs", "secretsmanager"})

    def test_runtime_cannot_write_shared_admission(self):
        resources = template()["Resources"]
        for name in ("Boundary", "ConsumerBoundary"):
            statements = resources[name]["Properties"]["PolicyDocument"]["Statement"]
            writes = next(statement for statement in statements if statement.get("Sid") == "WriteOwnerState")
            self.assertEqual(writes["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"],
                             [{"Fn::Sub": "owner#${OwnerSubject}"}])
            self.assertEqual(writes["Condition"]["Null"], {"dynamodb:LeadingKeys": "false"})
