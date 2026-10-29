"""Infrastructure review, exact owner approval and single-use dispatch tests; no AWS."""
from contextlib import contextmanager
import copy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from deployment.hosting import template
from personal_dev_agent.config import Settings
from personal_dev_agent.aws.infrastructure import InfrastructureService
from personal_dev_agent.aws.plan_store import PlanStore
from personal_dev_agent.aws.plans import PlanError, cost_review, retention_plan, scope, template_plan


TARGET = scope("pilot", "arn:aws:iam::145305170734:role/personal-dev-agent/pilot-infra-review")
BEFORE = {"scope": TARGET, "stack_id": "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/pilot/unique-id",
          "creation_time": 1000, "retention_days": 7}


def cost():
    return {"monthly_usd": "0.10", "assumptions": "Owner-reviewed test estimate for a bounded log volume.",
            "pricing_source": "https://aws.amazon.com/cloudwatch/pricing/", "verified_at": time.time(), "logs_eligible": True}


class FakeSession:
    def __init__(self):
        self.current = copy.deepcopy(BEFORE)
        self.writes, self.reads = 0, 0
        self.before_send = lambda: None
        self.on_snapshot = lambda: None
        self.after_write_error = False
        self.funding_value = {"observed": time.time(), "credits_usd": "200", "expires": time.time() + 3600}

    @contextmanager
    def open(self):
        yield self

    def snapshot(self):
        self.reads += 1
        self.on_snapshot()
        if self.after_write_error and self.writes:
            raise RuntimeError("Lost confirmation")
        return copy.deepcopy(self.current)

    def funding(self):
        return self.funding_value

    def increase(self, plan, guard):
        self.before_send()
        guard()
        self.writes += 1
        self.current = copy.deepcopy(plan["after"])
        return {"acknowledged": True, "operation": "logs:PutRetentionPolicy", "aws_request_id": "test-request"}


class InfrastructureReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.settings = Settings(workspace=Path(temporary.name).resolve())
        self.service = InfrastructureService(self.settings)
        self.api = FakeSession()
        self.factory = Mock(return_value=self.api)

    def prepare(self):
        return self.service.prepare_retention("request1", TARGET, copy.deepcopy(BEFORE), 14, cost())

    def approved(self):
        row = self.prepare()
        return self.service.store.decide(row["id"], row["digest"], "approved")

    def apply(self, row):
        return self.service._apply(row["id"], row["digest"], session_factory=self.factory)

    def test_resource_permission_and_section_diff_with_unknown_cost_and_rollback(self):
        before = template()
        after = copy.deepcopy(before)
        after["Resources"]["RuntimeRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"][0]["Action"].append("dynamodb:Scan")
        del after["Resources"]["Frontend"]
        after["Resources"]["NewQueue"] = {"Type": "AWS::SQS::Queue"}
        after["Conditions"]["Changed"] = {"Fn::Equals": [1, 2]}
        result = template_plan(TARGET, before, after)
        self.assertEqual({c["change"] for c in result["resource_diff"]}, {"add", "remove", "modify"})
        self.assertIn("RuntimeRole", {c["logical_id"] for c in result["permission_changes"]})
        self.assertIn("dynamodb:Scan", str(result["permission_changes"]))
        self.assertEqual(result["section_changes"][0]["section"], "Conditions")
        self.assertIsNone(result["cost"]["monthly_usd"])
        self.assertTrue(result["rollback"])
        self.assertNotEqual(result["before_digest"], result["after_digest"])

    def test_generic_templates_never_become_executable_even_when_approved(self):
        row = self.service.prepare_template("generic", TARGET, {"Resources": {}}, template())
        self.service.store.decide(row["id"], row["digest"], "approved")
        with self.assertRaisesRegex(PlanError, "infra_operation_not_implemented"):
            self.apply(row)
        self.factory.assert_not_called()

    def test_secret_defaults_and_values_are_not_reviewable(self):
        for value in ({"Resources": {}, "Parameters": {"Credential": {"NoEcho": True, "Default": "private"}}},
                      {"Resources": {"Thing": {"Type": "Custom::Thing", "Properties": {"SecretString": "private"}}}}):
            with self.assertRaises(PlanError):
                template_plan(TARGET, {"Resources": {}}, value)

    def test_only_retention_increases_and_agent_scope_are_supported(self):
        for days in (1, 7, 8, 365, True):
            with self.subTest(days=days), self.assertRaises(PlanError):
                retention_plan(TARGET, BEFORE, days, cost())
        with self.assertRaises(PlanError):
            scope("pilot", TARGET["role_arn"].replace("145305170734", "802823597623"))
        other = {**BEFORE, "scope": {**TARGET, "region": "us-east-1"}}
        with self.assertRaises(PlanError):
            retention_plan(TARGET, other, 14, cost())

    def test_default_live_apply_is_disabled_before_any_transport(self):
        row = self.approved()
        with patch("personal_dev_agent.aws.infrastructure._request") as request, self.assertRaisesRegex(PlanError, "infra_live_disabled"):
            self.service.apply(row["id"], row["digest"])
        request.assert_not_called()

    def test_approval_binds_owner_plan_version_request_and_digest(self):
        row = self.prepare()
        for key in ("owner", "id", "version", "request_id", "policy"):
            self.assertIn(key, row["plan"])
        with self.assertRaises(PlanError):
            self.service.store.decide(row["id"], "0" * 64, "approved")
        with self.assertRaisesRegex(PlanError, "infra_not_found"):
            PlanStore(self.settings, "other-owner").get(row["id"])
        with self.assertRaises(PlanError):
            self.apply(row)
        self.factory.assert_not_called()

    def test_rejection_revocation_and_expiry_prevent_dispatch(self):
        for decision in ("rejected", "revoked"):
            row = self.service.prepare_retention(decision, TARGET, BEFORE, 14, cost())
            self.service.store.decide(row["id"], row["digest"], decision)
            with self.assertRaises(PlanError):
                self.apply(row)
        row = self.approved()
        with patch("time.time", return_value=time.time() + 901), self.assertRaises(PlanError):
            self.apply(row)
        self.factory.assert_not_called()

    def test_stable_request_and_payload_binding(self):
        review = cost()
        row = self.service.prepare_retention("stable", TARGET, BEFORE, 14, review)
        same = self.service.prepare_retention("stable", TARGET, BEFORE, 14, review)
        self.assertEqual(row["id"], same["id"])
        with self.assertRaisesRegex(PlanError, "infra_request_changed"):
            self.service.prepare_retention("stable", TARGET, BEFORE, 30, review)

    def test_tampered_stored_payload_is_rejected(self):
        row = self.approved()
        with self.service.store._db() as db:
            db.execute("UPDATE plans SET payload=REPLACE(payload,'retention_increase','delete_everything') WHERE id=?", (row["id"],))
        with self.assertRaisesRegex(PlanError, "infra_plan_binding_invalid"):
            self.apply(row)
        self.factory.assert_not_called()

    def test_success_records_intent_acknowledgement_and_verified_receipt_no_replay(self):
        row = self.approved()
        result = self.apply(row)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["receipt"]["verified_after"]["retention_days"], 14)
        self.assertEqual([e["kind"] for e in result["events"]], ["prepared", "approved", "dispatch_intent", "acknowledged", "completed"])
        self.assertEqual(self.apply(row), result)
        self.assertEqual(self.api.writes, 1)
        self.assertEqual(self.factory.call_count, 1)

    def test_changed_resource_or_retention_prevents_write(self):
        for key, value in (("creation_time", 2000), ("retention_days", 30), ("stack_id", BEFORE["stack_id"] + "changed")):
            row = self.service.prepare_retention("drift-" + key, TARGET, BEFORE, 14, cost())
            self.service.store.decide(row["id"], row["digest"], "approved")
            self.api.current = {**BEFORE, key: value}
            with self.assertRaisesRegex(PlanError, "infra_external_state_changed"):
                self.apply(row)
            self.assertEqual(self.service.store.get(row["id"])["decision"], "invalidated")
            self.api.current = copy.deepcopy(BEFORE)
            with self.assertRaisesRegex(PlanError, "infra_current_exact_approval_required"):
                self.apply(row)
        self.assertEqual(self.api.writes, 0)
        self.assertEqual(self.service.store.get(row["id"])["state"], "prepared")

    def test_missing_expired_or_insufficient_funding_prevents_dispatch(self):
        row = self.approved()
        for funding in ({}, {"observed": time.time() - 61, "expires": time.time() + 1000, "credits_usd": "200"},
                        {"observed": time.time(), "expires": time.time() - 1, "credits_usd": "200"},
                        {"observed": time.time(), "expires": time.time() + 1000, "credits_usd": "0.01"}):
            self.api.funding_value = funding
            with self.assertRaisesRegex(PlanError, "infra_current_free_funding_required"):
                self.apply(row)
        self.assertEqual(self.api.writes, 0)

    def test_revoke_at_final_guard_stops_send_but_preserves_uncertain_intent(self):
        row = self.approved()
        self.api.before_send = lambda: self.service.store.decide(row["id"], row["digest"], "revoked")
        with self.assertRaises(PlanError):
            self.apply(row)
        self.assertEqual(self.api.writes, 0)
        self.assertEqual(self.service.store.get(row["id"])["state"], "uncertain")
        self.assertIn("dispatch_intent", str(self.service.store.get(row["id"])["events"]))

    def test_lost_confirmation_is_uncertain_and_never_retried(self):
        row = self.approved()
        self.api.after_write_error = True
        with self.assertRaises(RuntimeError):
            self.apply(row)
        record = self.service.store.get(row["id"])
        self.assertEqual(record["state"], "uncertain")
        self.assertTrue(record["receipt"]["acknowledged"])
        with self.assertRaises(PlanError):
            self.apply(row)
        self.assertEqual(self.api.writes, 1)

    def test_concurrent_apply_cannot_acquire_plan_lock(self):
        row = self.approved()
        with self.service.store.run_lock(row["id"]) as acquired:
            self.assertTrue(acquired)
            with self.assertRaisesRegex(PlanError, "infra_already_running"):
                self.apply(row)
        self.factory.assert_not_called()

    def test_expired_quote_and_shutdown_block_even_current_approval(self):
        expired = {**cost(), "verified_at": time.time() - 1000}
        row = self.service.prepare_retention("expired-cost", TARGET, BEFORE, 14, expired)
        self.service.store.decide(row["id"], row["digest"], "approved")
        with self.assertRaisesRegex(PlanError, "infra_cost_review_expired"):
            self.apply(row)
        row = self.approved()
        with patch("personal_dev_agent.aws.infrastructure.SHUTDOWN", time.time() - 1), self.assertRaisesRegex(PlanError, "infra_shutdown_deadline"):
            self.apply(row)
        self.factory.assert_not_called()

    def test_infrastructure_role_grants_only_owned_retention_write_and_metadata_funding_reads(self):
        resources = template()["Resources"]
        role = resources["InfrastructureRole"]["Properties"]
        self.assertEqual(role["PermissionsBoundary"], {"Ref": "InfrastructureBoundary"})
        policy = role["Policies"][0]["PolicyDocument"]
        self.assertEqual(policy, resources["InfrastructureBoundary"]["Properties"]["PolicyDocument"])
        allow = [s for s in policy["Statement"] if s["Effect"] == "Allow"]
        self.assertEqual({a for s in allow for a in s["Action"]}, {
            "logs:PutRetentionPolicy", "logs:DescribeLogGroups", "cloudformation:DescribeStackResource",
            "sts:GetCallerIdentity", "freetier:GetAccountPlanState"})
        write = next(s for s in allow if "logs:PutRetentionPolicy" in s["Action"])
        self.assertEqual(write["Resource"], {"Fn::GetAtt": ["ApiLogs", "Arn"]})
        self.assertTrue(any(s.get("NotAction") and s["Effect"] == "Deny" for s in policy["Statement"]))

    def test_different_plans_share_controller_lock_before_any_aws_calls(self):
        first = self.approved()
        second = self.service.prepare_retention("different-request", TARGET, BEFORE, 30, cost())
        self.service.store.decide(second["id"], second["digest"], "approved")
        with self.service.store.run_lock("0" * 32) as acquired:
            self.assertTrue(acquired)
            for row in (first, second):
                with self.assertRaisesRegex(PlanError, "infra_already_running"):
                    self.apply(row)
        self.factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
