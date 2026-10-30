import unittest
from unittest.mock import Mock

from personal_dev_agent.live.cloud_shutdown import shutdown, ShutdownError

STACK = "arn:aws:cloudformation:ap-southeast-2:145305170734:stack/agent/1234"
FUNCTION = "arn:aws:lambda:ap-southeast-2:145305170734:function:agent-api"


class CloudShutdownTests(unittest.TestCase):
    def test_expiry_disables_and_confirms_exact_function(self):
        client = Mock()
        client.list_tags.return_value = {"Tags": {"AgentStackId": STACK}}
        client.get_function_concurrency.return_value = {"ReservedConcurrentExecutions": 0}
        result = shutdown([FUNCTION], client, stack_id=STACK, now=10, deadline=10)
        client.put_function_concurrency.assert_called_once_with(
            FunctionName=FUNCTION, ReservedConcurrentExecutions=0)
        self.assertFalse(result["resources_deleted"])
        self.assertFalse(result["active_executions_terminated"])

    def test_not_due_and_foreign_resources_never_mutate(self):
        client = Mock()
        with self.assertRaises(ShutdownError):
            shutdown([FUNCTION], client, stack_id=STACK, now=9, deadline=10)
        client.list_tags.assert_not_called()
        client.list_tags.return_value = {"Tags": {"AgentStackId": "another-stack"}}
        with self.assertRaises(ShutdownError):
            shutdown([FUNCTION], client, stack_id=STACK, now=10, deadline=10)
        client.put_function_concurrency.assert_not_called()

    def test_all_ownership_is_checked_before_first_mutation(self):
        client = Mock()
        client.list_tags.side_effect = [{"Tags": {"AgentStackId": STACK}}, {"Tags": {}}]
        with self.assertRaises(ShutdownError):
            shutdown([FUNCTION, FUNCTION + "-jobs"], client, stack_id=STACK, now=10, deadline=10)
        client.put_function_concurrency.assert_not_called()
