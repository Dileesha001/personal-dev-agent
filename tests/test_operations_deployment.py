import unittest

from deployment.operations import template


class OperationsDeploymentTests(unittest.TestCase):
    def test_controls_are_scheduled_and_scoped_to_control_partition(self):
        resources = template()["Resources"]
        self.assertEqual(resources["Periodic"]["Properties"]["ScheduleExpression"], "rate(1 minute)")
        self.assertEqual(resources["Expiry"]["Properties"]["Targets"][0]["Input"], '{"operation": "expiry"}')
        statements = resources["Boundary"]["Properties"]["PolicyDocument"]["Statement"]
        state = next(statement for statement in statements if "dynamodb:GetItem" in statement["Action"])
        self.assertEqual(state["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"], ["control#runtime"])
        self.assertEqual(state["Condition"]["Null"], {"dynamodb:LeadingKeys": "false"})
        for statement in statements:
            actions = statement["Action"]
            actions = [actions] if isinstance(actions, str) else actions
            self.assertNotIn("ec2:RunInstances", actions)
            self.assertNotIn("iam:PassRole", actions)

    def test_cloudwatch_publication_is_bound_to_owned_alarm_arns(self):
        resources = template()["Resources"]
        statement = resources["AlarmTopicPolicy"]["Properties"]["PolicyDocument"]["Statement"][1]
        self.assertEqual(statement["Principal"], {"Service": "cloudwatch.amazonaws.com"})
        self.assertIn("aws:SourceAccount", statement["Condition"]["StringEquals"])
        self.assertEqual(len(statement["Condition"]["ArnEquals"]["aws:SourceArn"]), 4)
        owner = resources["AlarmTopicPolicy"]["Properties"]["PolicyDocument"]["Statement"][0]
        self.assertFalse(any("*" in action for action in owner["Action"]))
        statements = resources["AlarmTopicPolicy"]["Properties"]["PolicyDocument"]["Statement"]
        self.assertEqual(len({entry["Sid"] for entry in statements}), len(statements))
