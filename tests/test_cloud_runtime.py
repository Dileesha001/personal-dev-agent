import os
import unittest
from unittest.mock import patch

from personal_dev_agent.web.cloud_runtime import api_handler, queue_handler


CONFIG = {"AGENT_OWNER_SUBJECT": "owner", "AGENT_OWNER_ISSUER": "issuer",
          "AGENT_OWNER_CLIENT_ID": "client", "AGENT_GATEWAY_ID": "gateway",
          "AGENT_QUEUE_ARN": "arn:aws:sqs:ap-southeast-2:145305170734:jobs"}


class CloudRuntimeTests(unittest.TestCase):
    def test_unauthorized_request_never_constructs_cloud_clients(self):
        with patch.dict(os.environ, CONFIG), patch(
                "personal_dev_agent.web.cloud_runtime.components") as factory:
            response = api_handler({}, None)
            self.assertEqual(response["statusCode"], 401)
            factory.assert_not_called()

    def test_foreign_queue_never_constructs_cloud_clients(self):
        with patch.dict(os.environ, CONFIG), patch(
                "personal_dev_agent.web.cloud_runtime.components") as factory:
            with self.assertRaises(RuntimeError):
                queue_handler({"Records": [{"eventSource": "aws:sqs",
                    "eventSourceARN": "arn:aws:sqs:ap-southeast-2:000000000000:jobs"}]}, None)
            factory.assert_not_called()

    def test_batch_size_is_one_to_bound_execution_and_recovery(self):
        with patch.dict(os.environ, CONFIG), patch(
                "personal_dev_agent.web.cloud_runtime.components") as factory:
            with self.assertRaises(RuntimeError):
                queue_handler({"Records": []}, None)
            factory.assert_not_called()
