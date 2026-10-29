"""Dependency-free AWS read catalogue, scope and dispatch boundary tests."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from deployment.hosting import template
from personal_dev_agent.aws import AwsReadConnector, AwsReadError, ReadScope
from personal_dev_agent.aws.transport import _worker
from personal_dev_agent.adapters.models.contract import ProviderError


ROLE = "arn:aws:iam::145305170734:role/personal-dev-agent/pilot-aws-read"


class AwsReadTests(unittest.TestCase):
    def setUp(self):
        self.scope = ReadScope(ROLE, ("pilot",))

    def test_default_is_disabled_without_credentials_or_network(self):
        with patch("personal_dev_agent.aws.transport.request") as request:
            with self.assertRaisesRegex(AwsReadError, "aws_disabled"):
                AwsReadConnector(self.scope).execute("aws_identity", {})
            request.assert_not_called()

    def test_wrong_account_region_setup_and_malformed_scope_are_rejected(self):
        for arguments in ({"account": "802823597623"}, {"region": "us-east-1"},
                          {"role_arn": "arn:aws:iam::145305170734:role/AccountFullAccessRole"},
                          {"role_arn": ROLE.replace("145305170734", "802823597623")},
                          {"stacks": ("pilot", "pilot")}, {"stacks": ["pilot"]},
                          {"stacks": ("arn:aws:cloudformation:ap-southeast-2:802823597623:stack/x/y",)}):
            with self.subTest(arguments=arguments), self.assertRaisesRegex(AwsReadError, "aws_invalid_scope"):
                ReadScope(**({"role_arn": ROLE} | arguments))
        with self.assertRaisesRegex(AwsReadError, "aws_invalid_scope"):
            AwsReadConnector(self.scope, profile="personal-dev-agent-setup")

    def test_unoffered_operations_arguments_accounts_and_stack_injection_never_dispatch(self):
        transport = Mock()
        connector = AwsReadConnector(self.scope, enabled=True, transport=transport)
        for name, args in (("delete_stack", {"stack": "pilot"}), ("aws_identity", {"account": "802823597623"}),
                           ("aws_cost_status", {"endpoint": "https://attacker"}),
                           ("aws_stack_inventory", {}), ("aws_stack_inventory", {"stack": "other"}),
                           ("aws_stack_inventory", {"stack": "pilot", "command": "delete"})):
            with self.subTest(name=name, args=args), self.assertRaisesRegex(AwsReadError, "aws_invalid_arguments"):
                connector.execute(name, args)
        transport.assert_not_called()

    def test_cancel_before_dispatch(self):
        cancel = threading.Event()
        cancel.set()
        transport = Mock()
        with self.assertRaisesRegex(AwsReadError, "aws_cancelled"):
            AwsReadConnector(self.scope, enabled=True, transport=transport, cancel=cancel).execute("aws_identity", {})
        transport.assert_not_called()

    def test_bindings_keep_credentials_and_scope_out_of_arguments(self):
        transport = Mock(return_value={"ok": True})
        connector = AwsReadConnector(self.scope, enabled=True, transport=transport)
        tools = connector.tools()
        self.assertEqual([t.definition.name for t in tools], ["aws_identity", "aws_stack_inventory", "aws_cost_status"])
        for tool in tools:
            schema = json.loads(tool.definition.parameters_json)
            self.assertFalse(schema["additionalProperties"])
            args = {"stack": "pilot"} if tool.definition.name == "aws_stack_inventory" else {}
            tool.validate(args)
            self.assertTrue(tool.execute(args)["ok"])
        self.assertEqual([t.definition.name for t in AwsReadConnector(ReadScope(ROLE)).tools()], ["aws_identity", "aws_cost_status"])

    def test_secret_oversized_and_nonfinite_results_are_not_returned(self):
        for value in ({"ok": True, "data": "x" * 16385}, {"ok": True, "data": float("nan")},
                      {"ok": "yes"}, {"ok": True, "data": "Bearer super-secret-value"}):
            with self.subTest(value_type=type(value)), self.assertRaisesRegex(AwsReadError, "aws_invalid_response"):
                AwsReadConnector(self.scope, enabled=True, transport=Mock(return_value=value)).execute("aws_identity", {})

    def test_process_worker_reports_only_safe_error(self):
        connection = Mock()
        _worker(connection, (self.scope, "delete_stack", {}, None), 1)
        result = json.loads(connection.send_bytes.call_args.args[0])
        self.assertEqual(result, {"result": {"ok": False, "error": "aws_invalid_arguments"}})
        connection.close.assert_called_once()

    def test_read_role_has_no_writes_cost_explorer_or_secret_capabilities(self):
        resources = template()["Resources"]
        role = resources["AwsReadRole"]["Properties"]
        self.assertEqual(role["RoleName"], {"Fn::Sub": "${AWS::StackName}-aws-read"})
        self.assertEqual(role["PermissionsBoundary"], {"Ref": "AwsReadBoundary"})
        trusts = role["AssumeRolePolicyDocument"]["Statement"]
        self.assertEqual(trusts[1]["Principal"], {"AWS": "arn:aws:iam::145305170734:role/managed/AccountFullAccessRole"})
        self.assertEqual(len(trusts), 2)
        policy = role["Policies"][0]["PolicyDocument"]
        self.assertEqual(policy, resources["AwsReadBoundary"]["Properties"]["PolicyDocument"])
        allow = [s for s in policy["Statement"] if s["Effect"] == "Allow"]
        self.assertEqual({a for s in allow for a in s["Action"]}, {
            "sts:GetCallerIdentity", "cloudformation:ListStackResources",
            "freetier:GetAccountPlanState", "freetier:GetFreeTierUsage"})
        inventory = next(s for s in allow if s["Sid"] == "SelectedStackInventory")
        self.assertIn("stack/${AWS::StackName}/*", inventory["Resource"]["Fn::Sub"])
        self.assertTrue(any(s.get("NotAction") and s["Effect"] == "Deny" for s in policy["Statement"]))

    def test_process_transport_has_fixed_deadline_and_safe_cancellation(self):
        from personal_dev_agent.aws.transport import request
        with patch("personal_dev_agent.aws.transport._invoke", return_value={"ok": True}) as invoke:
            self.assertTrue(request(self.scope, "aws_identity", {}, None, None)["ok"])
        self.assertEqual(invoke.call_args.args[1], 20)
        self.assertIs(invoke.call_args.kwargs["worker"], _worker)
        cancel = threading.Event()
        cancel.set()
        with patch("personal_dev_agent.aws.transport._invoke", side_effect=ProviderError("disabled")), \
                self.assertRaisesRegex(AwsReadError, "aws_cancelled"):
            request(self.scope, "aws_identity", {}, None, cancel)


if __name__ == "__main__":
    unittest.main()
