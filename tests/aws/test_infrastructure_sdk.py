"""SDK wire contracts for the sole infrastructure mutation; never use real credentials."""
from datetime import datetime, timezone
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.stub import Stubber

from personal_dev_agent.aws.infrastructure_sdk import RetentionSession
from personal_dev_agent.aws.plans import PlanError, retention_plan
from tests.test_infrastructure_review import TARGET, BEFORE, cost


IDENTITY = {"Account": "145305170734", "UserId": "test:session",
            "Arn": "arn:aws:sts::145305170734:assumed-role/pilot-infra-review/session"}
DETAIL = {"StackId": BEFORE["stack_id"], "StackName": "pilot", "LogicalResourceId": "ApiLogs",
          "PhysicalResourceId": TARGET["log_group"], "ResourceType": "AWS::Logs::LogGroup",
          "ResourceStatus": "CREATE_COMPLETE", "LastUpdatedTimestamp": datetime.now(timezone.utc)}
GROUP = {"logGroupName": TARGET["log_group"], "creationTime": BEFORE["creation_time"], "retentionInDays": 7,
         "arn": "arn:aws:logs:ap-southeast-2:145305170734:log-group:" + TARGET["log_group"] + ":*"}


class InfrastructureSDKTests(unittest.TestCase):
    def setUp(self):
        real = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing",
                             aws_session_token="testing", region_name="ap-southeast-2")
        self.clients, self.stubs = {}, {}
        for service in ("sts", "cloudformation", "logs", "freetier"):
            client = self.clients[service] = real.client(service)
            stub = self.stubs[service] = Stubber(client)
            stub.activate()
            self.addCleanup(stub.deactivate)
            self.addCleanup(client.close)
        self.session = Mock()
        self.session.get_credentials.return_value.get_frozen_credentials.return_value = SimpleNamespace(
            access_key="testing", secret_key="testing", token="testing")
        self.session.client.side_effect = lambda name, **kwargs: self.clients[name]
        patcher = patch("boto3.Session", return_value=self.session)
        patcher.start()
        self.addCleanup(patcher.stop)

    def identities(self, count, identity=IDENTITY):
        for _ in range(count):
            self.stubs["sts"].add_response("get_caller_identity", identity, {})

    def snapshot_responses(self, detail=DETAIL, group=GROUP):
        self.stubs["cloudformation"].add_response("describe_stack_resource", {"StackResourceDetail": detail},
            {"StackName": "pilot", "LogicalResourceId": "ApiLogs"})
        self.stubs["logs"].add_response("describe_log_groups", {"logGroups": [group]},
            {"logGroupNamePrefix": TARGET["log_group"], "limit": 50})

    def test_snapshot_binds_cloudformation_physical_resource_creation_time_and_retention(self):
        self.identities(3)
        self.snapshot_responses()
        with RetentionSession(TARGET).open() as api:
            self.assertEqual(api.snapshot(), BEFORE)
        self.session.get_credentials.assert_called_once()
        for call in self.session.client.call_args_list:
            region = "us-east-1" if call.args[0] == "freetier" else "ap-southeast-2"
            self.assertEqual(call.kwargs["endpoint_url"], f"https://{call.args[0]}.{region}.amazonaws.com")
            self.assertEqual(call.kwargs["aws_session_token"], "testing")
            self.assertEqual(call.kwargs["config"].retries["total_max_attempts"], 1)
            self.assertTrue(call.kwargs["config"].ignore_configured_endpoint_urls)

    def test_wrong_account_and_setup_identity_stop_before_any_resource_read(self):
        for identity in ({**IDENTITY, "Account": "802823597623"},
                         {**IDENTITY, "Arn": IDENTITY["Arn"].replace("pilot-infra-review", "AccountFullAccessRole")}):
            self.identities(1, identity)
            with self.assertRaisesRegex(PlanError, "infra_account_or_role_mismatch"):
                with RetentionSession(TARGET).open():
                    self.fail("must never open")

    def test_wrong_stack_resource_mapping_never_reads_logs(self):
        self.identities(2)
        self.stubs["cloudformation"].add_response("describe_stack_resource", {
            "StackResourceDetail": {**DETAIL, "PhysicalResourceId": "/unowned/group"}},
            {"StackName": "pilot", "LogicalResourceId": "ApiLogs"})
        with self.assertRaisesRegex(PlanError, "infra_resource_ownership_changed"):
            with RetentionSession(TARGET).open() as api:
                api.snapshot()

    def test_wrong_log_group_arn_is_rejected(self):
        self.identities(3)
        self.snapshot_responses(group={**GROUP, "arn": GROUP["arn"].replace("145305170734", "802823597623")})
        with self.assertRaisesRegex(PlanError, "infra_resource_ownership_changed"):
            with RetentionSession(TARGET).open() as api:
                api.snapshot()

    def test_funding_requires_free_active_positive_usd_with_expiry(self):
        base = {"accountId": "145305170734", "accountPlanType": "FREE", "accountPlanStatus": "ACTIVE",
                "accountPlanRemainingCredits": {"amount": 100.0, "unit": "USD"},
                "accountPlanExpirationDate": datetime.fromtimestamp(time.time() + 3600, timezone.utc)}
        self.identities(2)
        self.stubs["freetier"].add_response("get_account_plan_state", base, {})
        with RetentionSession(TARGET).open() as api:
            self.assertEqual(api.funding()["credits_usd"], "100.0")
        for bad in ({**base, "accountPlanType": "PAID"}, {**base, "accountId": "802823597623"},
                    {**base, "accountPlanStatus": "EXPIRED"},
                    {**base, "accountPlanRemainingCredits": {"amount": 0.0, "unit": "USD"}}):
            self.identities(2)
            self.stubs["freetier"].add_response("get_account_plan_state", bad, {})
            with self.assertRaisesRegex(PlanError, "infra_current_free_funding_required"):
                with RetentionSession(TARGET).open() as api:
                    api.funding()

    def test_exact_fixed_write_and_final_identity_guard(self):
        self.identities(2)
        self.stubs["logs"].add_response("put_retention_policy", {"ResponseMetadata": {"RequestId": "verified-request"}},
            {"logGroupName": TARGET["log_group"], "retentionInDays": 14})
        guard = Mock()
        with RetentionSession(TARGET).open() as api:
            receipt = api.increase(retention_plan(TARGET, BEFORE, 14, cost()), guard)
        self.assertTrue(receipt["acknowledged"])
        guard.assert_called_once()
        self.stubs["logs"].assert_no_pending_responses()

    def test_final_guard_rejection_never_sends_put(self):
        self.identities(2)
        with self.assertRaisesRegex(PlanError, "revoked"):
            with RetentionSession(TARGET).open() as api:
                api.increase(retention_plan(TARGET, BEFORE, 14, cost()), Mock(side_effect=PlanError("revoked")))

    def test_identity_drift_immediately_before_put_never_writes(self):
        self.identities(1)
        self.identities(1, {**IDENTITY, "Account": "802823597623"})
        guard = Mock()
        with self.assertRaisesRegex(PlanError, "infra_account_or_role_mismatch"):
            with RetentionSession(TARGET).open() as api:
                api.increase(retention_plan(TARGET, BEFORE, 14, cost()), guard)
        guard.assert_not_called()

    def test_sdk_denial_has_safe_error_and_is_not_retried(self):
        self.identities(2)
        self.stubs["logs"].add_client_error("put_retention_policy", "AccessDeniedException", "SECRET", 403,
            expected_params={"logGroupName": TARGET["log_group"], "retentionInDays": 14})
        with self.assertRaises(PlanError) as caught:
            with RetentionSession(TARGET).open() as api:
                api.increase(retention_plan(TARGET, BEFORE, 14, cost()), Mock())
        self.assertNotIn("SECRET", str(caught.exception))
        self.assertEqual(str(caught.exception), "infra_aws_authentication")
        self.stubs["logs"].assert_no_pending_responses()

    def test_setup_profile_rejected_before_sdk_session_creation(self):
        with self.assertRaisesRegex(PlanError, "infra_scoped_profile_required"):
            RetentionSession(TARGET, "personal-dev-agent-setup")
        self.session.client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
