from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from personal_dev_agent.live.operations import check, funding_reason
from personal_dev_agent.live.limits import SHUTDOWN


APP = "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/app/1234"
WORKER = "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/worker/1234"
NOW = 1793000000


class OperationsTests(unittest.TestCase):
    def test_warm_invocations_reuse_sdk_clients_and_construction_failure_can_retry(self):
        from personal_dev_agent.live import operations
        with patch.object(operations, "_runtime_clients", None), patch("boto3.Session") as factory, patch.dict(
                "os.environ", {"STATE_TABLE": "table"}):
            factory.side_effect = [RuntimeError("construction failed"), Mock()]
            with self.assertRaises(RuntimeError):
                operations.runtime_clients()
            first = operations.runtime_clients()
            self.assertIs(operations.runtime_clients(), first)
            self.assertEqual(factory.call_count, 2)
            self.assertEqual(len(first), 6)

    def setUp(self):
        self.clients = {name: Mock() for name in ("sts", "funding", "table", "lambda", "ec2", "sns")}
        self.clients["sts"].get_caller_identity.return_value = {"Account": "145305170734"}
        self.plan = {"accountId": "145305170734", "accountPlanType": "FREE", "accountPlanStatus": "ACTIVE",
            "accountPlanRemainingCredits": {"amount": 200},
            "accountPlanExpirationDate": datetime.fromtimestamp(SHUTDOWN + 86400, timezone.utc)}
        self.clients["funding"].get_account_plan_state.return_value = self.plan
        self.clients["table"].get_item.return_value = {"Item": {
            "enabled": True, "generation": 1, "account_id": "145305170734"}}
        self.clients["lambda"].list_tags.return_value = {"Tags": {"AgentStackId": APP}}
        self.clients["lambda"].get_function_concurrency.return_value = {"ReservedConcurrentExecutions": 0}
        self.clients["ec2"].get_paginator.return_value.paginate.return_value = []
        self.config = {"functions": ["arn:aws:lambda:ap-southeast-2:145305170734:function:api",
            "arn:aws:lambda:ap-southeast-2:145305170734:function:jobs"],
            "application_stack_id": APP, "worker_stack_id": WORKER,
            "worker_template_id": "lt-12345678", "topic_arn": "topic"}

    def test_healthy_check_refreshes_existing_admission_without_enabling_disabled_state(self):
        self.assertEqual(check({}, self.clients, self.config, clock=lambda: NOW)["status"], "ready")
        self.clients["lambda"].put_function_concurrency.assert_not_called()
        self.clients["sns"].publish.assert_not_called()
        self.clients["table"].get_item.return_value["Item"]["enabled"] = False
        result = check({}, self.clients, self.config, clock=lambda: NOW)
        self.assertEqual(result["reason"], "already_disabled")
        self.assertEqual(self.clients["table"].put_item.call_count, 1)

    def test_expiry_disables_and_notifies_without_deleting_retained_data(self):
        result = check({}, self.clients, self.config, clock=lambda: SHUTDOWN)
        self.assertEqual(result["reason"], "expiry_shutdown")
        self.assertEqual(result["status"], "disabled")
        self.assertFalse(result["retained_data_deleted"])
        self.assertEqual(self.clients["lambda"].put_function_concurrency.call_count, 2)
        self.assertFalse(self.clients["table"].update_item.call_args.kwargs["ExpressionAttributeValues"][":disabled"])
        self.clients["sns"].publish.assert_called_once()

    def test_funding_failure_is_fail_closed(self):
        self.clients["funding"].get_account_plan_state.side_effect = TimeoutError
        result = check({}, self.clients, self.config, clock=lambda: NOW)
        self.assertEqual(result["reason"], "funding_unavailable")
        self.clients["table"].update_item.assert_called_once()

    def test_only_owned_worker_instances_are_terminated(self):
        good = {"InstanceId": "i-12345678", "Tags": [{"Key": key, "Value": value} for key, value in {
            "AgentStackId": WORKER, "AgentJobId": "a" * 32, "aws:ec2launchtemplate:id": "lt-12345678"}.items()]}
        foreign = {"InstanceId": "i-87654321", "Tags": []}
        self.clients["ec2"].get_paginator.return_value.paginate.return_value = [
            {"Reservations": [{"Instances": [good, foreign]}]}]
        result = check({"operation": "disable"}, self.clients, self.config, clock=lambda: NOW)
        self.clients["ec2"].terminate_instances.assert_called_once_with(InstanceIds=["i-12345678"])
        self.assertIn("worker_ownership_mismatch", result["errors"])
        self.assertFalse(result["worker_cleanup_confirmed"])

    def test_wrong_account_and_enable_operation_never_mutate(self):
        with self.assertRaises(ValueError):
            check({"operation": "enable"}, self.clients, self.config)
        self.clients["sts"].get_caller_identity.return_value = {"Account": "excluded"}
        with self.assertRaises(ValueError):
            check({}, self.clients, self.config)
        self.clients["table"].put_item.assert_not_called()
        self.clients["table"].update_item.assert_not_called()
        self.clients["lambda"].put_function_concurrency.assert_not_called()

    def test_credit_reserve_and_plan_upgrade_stop_admission(self):
        for key, value in (("accountPlanType", "PAID"), ("accountPlanStatus", "EXPIRED"), ("accountId", "excluded")):
            self.assertEqual(funding_reason({**self.plan, key: value}, NOW), "funding_unavailable")
        self.assertEqual(funding_reason({**self.plan, "accountPlanRemainingCredits": {"amount": 0.99}}, NOW), "funding_unavailable")

    def test_scheduled_expiry_stops_within_safety_minute_and_rejects_early_invocation(self):
        with self.assertRaises(ValueError):
            check({"operation": "expiry"}, self.clients, self.config, clock=lambda: NOW)
        self.clients["table"].update_item.assert_not_called()
        result = check({"operation": "expiry"}, self.clients, self.config, clock=lambda: SHUTDOWN - 30)
        self.assertEqual(result["reason"], "expiry_shutdown")
