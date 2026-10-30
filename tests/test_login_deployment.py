import unittest

from deployment.login import template, SESSION_CODE


class LoginDeploymentTests(unittest.TestCase):
    def test_login_has_no_job_model_or_worker_permissions(self):
        document = template()
        for resource in document["Resources"].values():
            self.assertEqual(resource["Condition"], "AgentEnvironment")
        self.assertEqual(document["Parameters"]["OwnerSubject"]["Default"], "DENY_UNTIL_ENROLLED")
        pool = document["Resources"]["OwnerPool"]["Properties"]
        self.assertEqual(pool["MfaConfiguration"], "ON")
        self.assertEqual(pool["UserPoolTier"], "LITE")
        client = document["Resources"]["Client"]["Properties"]
        self.assertFalse(client["GenerateSecret"])
        self.assertEqual(client["AllowedOAuthFlows"], ["code"])
        statement = document["Resources"]["Boundary"]["Properties"]["PolicyDocument"]["Statement"]
        self.assertEqual(statement[0]["Action"], ["logs:CreateLogStream", "logs:PutLogEvents"])

    def test_api_cache_is_disabled_and_lambda_source_is_valid(self):
        config = template()["Resources"]["Distribution"]["Properties"]["DistributionConfig"]
        for behavior in [config["DefaultCacheBehavior"], *config["CacheBehaviors"]]:
            self.assertEqual(behavior["MaxTTL"], 0)
            self.assertEqual(behavior["MinTTL"], 0)
        compile(SESSION_CODE, "session.py", "exec")
