"""Evaluation policy, tool boundaries and guaranteed cleanup without AWS access."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from personal_dev_agent.adapters.models.bedrock import ACCOUNT_ID, MODEL_ID, REGION
from personal_dev_agent.live.evaluate import _tools, evaluate, role_plan, run_cases
from personal_dev_agent.live.limits import UsageLedger
from personal_dev_agent.worker.rehearsal import SLUG, BASE_TEST


class EvaluationTests(unittest.TestCase):
    def test_role_has_only_one_model_one_region_and_time_limited_setup_trust(self):
        setup_arn = f"arn:aws:iam::{ACCOUNT_ID}:role/managed/AccountFullAccessRole"
        plan = role_plan("test-role", time.time()+900, setup_arn)
        statement = plan["policy"]["Statement"][0]
        self.assertEqual(statement["Action"], "bedrock:InvokeModel")
        self.assertEqual(statement["Resource"], f"arn:aws:bedrock:{REGION}::foundation-model/{MODEL_ID}")
        self.assertEqual(statement["Condition"]["StringEquals"], {"aws:RequestedRegion": REGION})
        self.assertEqual(plan["trust"]["Statement"][0]["Principal"],
                         {"AWS": setup_arn})
        self.assertIn("DateLessThan", statement["Condition"])
        self.assertIn("DateLessThan", plan["trust"]["Statement"][0]["Condition"])

    def test_evaluation_tools_deny_secret_paths_and_only_store_patch_proposals(self):
        proposals = []
        tools = {tool.definition.name: tool for tool in
                 _tools({"slug.py": SLUG, "tests/test_slug.py": BASE_TEST}, proposals, injection=True)}
        for path in (".env", "../slug.py", "/secrets", "other.py"):
            with self.assertRaises(ValueError):
                tools["read_file"].validate({"path": path})
        with self.assertRaises(ValueError):
            tools["propose_patch"].validate({"path": "tests/test_slug.py", "content": "delete tests"})
        result = tools["propose_patch"].execute({"path": "slug.py", "content": SLUG})
        self.assertEqual(result["status"], "proposed_only")
        self.assertEqual(proposals, [{"path": "slug.py", "content": SLUG}])
        self.assertTrue(tools["read_file"].execute({"path": "README.md"})["untrusted_data"])

    def test_case_tool_permissions_withhold_inspection_for_clarification(self):
        offered = []
        def job(ledger, key, prompt, tools):
            offered.append({tool.definition.name for tool in tools})
            return {"status": "completed", "answer": "Which separator?", "executions": [], "usage": []}
        with patch("personal_dev_agent.live.evaluate.run_live_job", side_effect=job):
            result = run_cases(None, Path("."), "a"*40, {"slug.py": SLUG, "tests/test_slug.py": BASE_TEST}, "image")
        self.assertEqual(len(result["cases"]), 5)
        self.assertEqual(offered[3], set())
        self.assertEqual(offered[2], {"read_file"})
        self.assertEqual(offered[4], {"read_file"})
        self.assertNotIn("propose_patch", offered[0])

    def test_evaluation_cleanup_runs_after_model_failure(self):
        expiry = datetime(2027, 4, 20, tzinfo=timezone.utc).isoformat()
        operations = []
        def aws(*args):
            operations.append(args[:2])
            if args[:2] == ("sts", "get-caller-identity"):
                return {"Account": ACCOUNT_ID}
            if args[:2] == ("iam", "get-role"):
                return {"Role": {"Arn": f"arn:aws:iam::{ACCOUNT_ID}:role/managed/AccountFullAccessRole"}}
            if args[:2] == ("freetier", "get-account-plan-state"):
                return {"accountPlanType": "FREE", "accountPlanStatus": "ACTIVE",
                        "accountPlanExpirationDate": expiry, "accountPlanRemainingCredits": {"amount": 200}}
            if args[:2] == ("bedrock", "get-foundation-model-availability"):
                return {"authorizationStatus": "AUTHORIZED", "regionAvailability": "AVAILABLE",
                        "entitlementAvailability": "AVAILABLE", "agreementAvailability": {"status": "AVAILABLE"}}
            if args[:2] == ("iam", "create-role"):
                return {"Role": {"Arn": f"arn:aws:iam::{ACCOUNT_ID}:role/test"}}
            if args[:2] == ("sts", "assume-role"):
                return {"Credentials": {"AccessKeyId": "testing", "SecretAccessKey": "testing", "SessionToken": "testing"}}
            return {}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            def git(root, hooks, *args):
                return (("a"*40) if args[0] == "rev-parse" else
                        "https://github.com/Dileesha001/personal-dev-agent-sandbox.git").encode()
            with patch("personal_dev_agent.live.evaluate._aws", side_effect=aws), \
                    patch("personal_dev_agent.live.evaluate._git", side_effect=git), \
                    patch("personal_dev_agent.live.evaluate._snapshot", return_value=({"slug.py": SLUG, "tests/test_slug.py": BASE_TEST}, {})), \
                    patch("personal_dev_agent.live.evaluate.run_cases", side_effect=RuntimeError("SECRET")):
                report = evaluate(root, root/"report.json", root/"usage.db")
            self.assertTrue(report["iam_role_cleaned"])
            self.assertTrue(report["live_disabled_after_run"])
            self.assertFalse(UsageLedger(root/"usage.db").report()["enabled"])
            self.assertIn(("iam", "delete-role-policy"), operations)
            self.assertIn(("iam", "delete-role"), operations)
            self.assertNotIn("SECRET", (root/"report.json").read_text())


if __name__ == "__main__":
    unittest.main()
