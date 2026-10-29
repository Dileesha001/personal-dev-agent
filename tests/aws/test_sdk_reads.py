"""Real SDK serialization/pagination with fake credentials and stubbed HTTP; no AWS calls."""
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.stub import Stubber

from personal_dev_agent.aws import AwsReadError, ReadScope
from personal_dev_agent.aws.transport import _sdk_read


ROLE = "arn:aws:iam::145305170734:role/personal-dev-agent/pilot-aws-read"
IDENTITY = {"Account": "145305170734", "UserId": "test:session",
            "Arn": "arn:aws:sts::145305170734:assumed-role/pilot-aws-read/session"}
STAMP = datetime(2026, 10, 29, tzinfo=timezone.utc)
PLAN = {"accountId": "145305170734", "accountPlanType": "FREE", "accountPlanStatus": "ACTIVE",
        "accountPlanRemainingCredits": {"amount": 199.99, "unit": "USD"}, "accountPlanExpirationDate": STAMP}
FILTER = {"filter": {"Dimensions": {"Key": "REGION", "Values": ["ap-southeast-2"], "MatchOptions": ["EQUALS"]}}, "maxResults": 15}


def resource(index):
    return {"LogicalResourceId": f"Resource{index}", "ResourceType": "AWS::S3::Bucket",
            "ResourceStatus": "CREATE_COMPLETE", "PhysicalResourceId": "PRIVATE-DO-NOT-RETURN",
            "LastUpdatedTimestamp": STAMP}


class AwsSDKReads(unittest.TestCase):
    def setUp(self):
        self.scope = ReadScope(ROLE, ("pilot",))
        session = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing",
                                aws_session_token="testing", region_name="ap-southeast-2")
        self.clients, self.stubs = {}, {}
        for name in ("sts", "cloudformation", "freetier"):
            client = session.client(name, region_name="us-east-1" if name == "freetier" else "ap-southeast-2")
            self.clients[name] = client
            stub = self.stubs[name] = Stubber(client)
            stub.activate()
            self.addCleanup(client.close)
            self.addCleanup(stub.deactivate)
        self.session = Mock()
        self.session.get_credentials.return_value.get_frozen_credentials.return_value = SimpleNamespace(
            access_key="testing", secret_key="testing", token="testing")
        self.session.client.side_effect = lambda name, **kw: self.clients[name]
        patcher = patch("boto3.Session", return_value=self.session)
        patcher.start()
        self.addCleanup(patcher.stop)

    def identities(self, count, identity=IDENTITY):
        for _ in range(count):
            self.stubs["sts"].add_response("get_caller_identity", identity, {})

    def assert_error(self, code, name, arguments):
        with self.assertRaises(AwsReadError) as caught:
            _sdk_read(self.scope, name, arguments)
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn("SECRET", str(caught.exception))

    def test_identity_freezes_credentials_and_pins_endpoints_no_retries(self):
        self.identities(1)
        self.assertEqual(_sdk_read(self.scope, "aws_identity", {})["account"], "145305170734")
        self.session.get_credentials.assert_called_once()
        for call in self.session.client.call_args_list:
            self.assertEqual(call.kwargs["aws_session_token"], "testing")
            self.assertEqual(call.kwargs["config"].retries["total_max_attempts"], 1)
            self.assertTrue(call.kwargs["config"].ignore_configured_endpoint_urls)
            self.assertEqual(call.kwargs["endpoint_url"], "https://sts.ap-southeast-2.amazonaws.com")

    def test_greenfield_wrong_role_setup_and_users_never_create_resource_clients(self):
        for identity in ({**IDENTITY, "Account": "802823597623"},
                         {**IDENTITY, "Arn": IDENTITY["Arn"].replace("pilot-aws-read", "AccountFullAccessRole")},
                         {**IDENTITY, "Arn": "arn:aws:iam::145305170734:user/setup"},
                         {**IDENTITY, "Arn": IDENTITY["Arn"].replace("145305170734", "802823597623")}):
            self.identities(1, identity)
            self.assert_error("authentication", "aws_stack_inventory", {"stack": "pilot"})
        self.assertTrue(all(call.args[0] == "sts" for call in self.session.client.call_args_list))

    def test_selected_inventory_projects_safe_fields_and_paginates(self):
        self.identities(3)
        self.stubs["cloudformation"].add_response("list_stack_resources", {
            "StackResourceSummaries": [resource(1)], "NextToken": "page2"}, {"StackName": "pilot"})
        self.stubs["cloudformation"].add_response("list_stack_resources", {
            "StackResourceSummaries": [resource(2)]}, {"StackName": "pilot", "NextToken": "page2"})
        result = _sdk_read(self.scope, "aws_stack_inventory", {"stack": "pilot"})
        self.assertEqual(len(result["resources"]), 2)
        self.assertFalse(result["truncated"])
        self.assertNotIn("PRIVATE-DO-NOT-RETURN", str(result))
        for stub in self.stubs.values():
            stub.assert_no_pending_responses()

    def test_inventory_is_bounded_and_does_not_fetch_third_page(self):
        self.identities(3)
        for token, next_token in ((None, "page2"), ("page2", "page3")):
            self.stubs["cloudformation"].add_response("list_stack_resources", {
                "StackResourceSummaries": [resource(1)], "NextToken": next_token},
                {"StackName": "pilot", **({"NextToken": token} if token else {})})
        result = _sdk_read(self.scope, "aws_stack_inventory", {"stack": "pilot"})
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["resources"]), 2)

    def test_identity_drift_stops_before_second_inventory_page(self):
        self.identities(2)
        self.identities(1, {**IDENTITY, "Account": "802823597623"})
        self.stubs["cloudformation"].add_response("list_stack_resources", {
            "StackResourceSummaries": [resource(1)], "NextToken": "page2"}, {"StackName": "pilot"})
        self.assert_error("authentication", "aws_stack_inventory", {"stack": "pilot"})
        self.stubs["cloudformation"].assert_no_pending_responses()

    def test_funding_snapshot_is_not_a_bill_and_uses_global_exception(self):
        self.identities(3)
        self.stubs["freetier"].add_response("get_account_plan_state", PLAN, {})
        self.stubs["freetier"].add_response("get_free_tier_usage", {"freeTierUsages": []}, FILTER)
        result = _sdk_read(self.scope, "aws_cost_status", {})
        self.assertEqual(result["remaining_credits"], {"amount": 199.99, "unit": "USD"})
        self.assertFalse(result["actual_bill_available"])
        self.assertEqual(result["offer_usage"], [])
        call = next(c for c in self.session.client.call_args_list if c.args[0] == "freetier")
        self.assertEqual(call.kwargs["endpoint_url"], "https://freetier.us-east-1.amazonaws.com")

    def test_wrong_account_in_funding_response_stops_usage(self):
        self.identities(2)
        self.stubs["freetier"].add_response("get_account_plan_state", {**PLAN, "accountId": "802823597623"}, {})
        self.assert_error("authentication", "aws_cost_status", {})

    def test_empty_missing_credits_is_unknown_not_zero(self):
        self.identities(3)
        plan = {k: v for k, v in PLAN.items() if k not in {"accountPlanRemainingCredits", "accountPlanExpirationDate"}}
        self.stubs["freetier"].add_response("get_account_plan_state", plan, {})
        self.stubs["freetier"].add_response("get_free_tier_usage", {"freeTierUsages": []}, FILTER)
        result = _sdk_read(self.scope, "aws_cost_status", {})
        self.assertIsNone(result["remaining_credits"])
        self.assertIsNone(result["expires_at"])

    def test_access_denied_and_throttling_are_safe_no_retries(self):
        for code, expected in (("AccessDenied", "authentication"), ("Throttling", "rate_limit"), ("ValidationError", "not_found")):
            self.identities(2)
            self.stubs["cloudformation"].add_client_error("list_stack_resources", code, "SECRET", 400,
                expected_params={"StackName": "pilot"})
            self.assert_error(expected, "aws_stack_inventory", {"stack": "pilot"})
        self.stubs["cloudformation"].assert_no_pending_responses()

    def test_long_lived_or_missing_credentials_never_call_sts(self):
        self.session.get_credentials.return_value.get_frozen_credentials.return_value.token = None
        self.assert_error("authentication", "aws_identity", {})
        self.session.get_credentials.return_value = None
        self.assert_error("authentication", "aws_identity", {})
        self.session.client.assert_not_called()

    def test_inventory_item_cap_preserves_partial_marker(self):
        self.identities(2)
        self.stubs["cloudformation"].add_response("list_stack_resources", {
            "StackResourceSummaries": [resource(i) for i in range(31)]}, {"StackName": "pilot"})
        result = _sdk_read(self.scope, "aws_stack_inventory", {"stack": "pilot"})
        self.assertEqual(len(result["resources"]), 30)
        self.assertTrue(result["truncated"])

    def test_funding_usage_filters_sydney_and_caps_pagination(self):
        self.identities(4)
        self.stubs["freetier"].add_response("get_account_plan_state", PLAN, {})
        row = {"service": "AWS Lambda", "region": "ap-southeast-2", "actualUsageAmount": 1.5,
               "limit": 10.0, "unit": "GB-seconds", "description": "DO-NOT-RETURN"}
        self.stubs["freetier"].add_response("get_free_tier_usage", {
            "freeTierUsages": [row], "nextToken": "page2"}, FILTER)
        self.stubs["freetier"].add_response("get_free_tier_usage", {
            "freeTierUsages": [row], "nextToken": "page3"}, {**FILTER, "nextToken": "page2"})
        result = _sdk_read(self.scope, "aws_cost_status", {})
        self.assertEqual(len(result["offer_usage"]), 2)
        self.assertTrue(result["truncated"])
        self.assertNotIn("DO-NOT-RETURN", str(result))
        for call in self.session.client.call_args_list:
            expected_region = "us-east-1" if call.args[0] == "freetier" else "ap-southeast-2"
            self.assertEqual(call.kwargs["endpoint_url"], f"https://{call.args[0]}.{expected_region}.amazonaws.com")
            self.assertEqual(call.kwargs["aws_access_key_id"], "testing")

    def test_out_of_region_usage_is_rejected_not_misreported(self):
        self.identities(3)
        self.stubs["freetier"].add_response("get_account_plan_state", PLAN, {})
        row = {"service": "AWS Lambda", "region": "us-west-2", "actualUsageAmount": 1.5,
               "limit": 10.0, "unit": "GB-seconds"}
        self.stubs["freetier"].add_response("get_free_tier_usage", {"freeTierUsages": [row]}, FILTER)
        self.assert_error("invalid_response", "aws_cost_status", {})

    def test_sdk_exception_bodies_and_timeout_details_are_not_exposed(self):
        from botocore.exceptions import ReadTimeoutError
        self.session.client.side_effect = ReadTimeoutError(endpoint_url="SECRET-ENDPOINT")
        self.assert_error("timeout", "aws_identity", {})


if __name__ == "__main__":
    unittest.main()
