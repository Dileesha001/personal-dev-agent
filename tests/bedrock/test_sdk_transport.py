"""Optional SDK tests. Run with --extra bedrock; every AWS response is stubbed."""
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock, patch

import boto3
from botocore.awsrequest import AWSResponse
from botocore.config import Config
from botocore.exceptions import NoCredentialsError, ReadTimeoutError
from botocore.stub import Stubber

from personal_dev_agent.adapters.models.bedrock import ACCOUNT_ID, MAX_BYTES, MODEL_ID, REGION
from personal_dev_agent.adapters.models.bedrock_transport import _BoundedSession, _sdk_call
from personal_dev_agent.adapters.models.contract import ProviderError


PAYLOAD = {"modelId": MODEL_ID, "messages": [{"role": "user", "content": [{"text": "Hi"}]}],
           "inferenceConfig": {"maxTokens": 16}}
IDENTITY = {"Account": ACCOUNT_ID, "UserId": "test:session",
            "Arn": f"arn:aws:sts::{ACCOUNT_ID}:assumed-role/AgentRuntime/session"}
RESPONSE = {"output": {"message": {"role": "assistant", "content": [{"text": "Hi"}]}},
            "stopReason": "end_turn", "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "metrics": {"latencyMs": 1}}


class SDKTests(unittest.TestCase):
    def setUp(self):
        # Dummy credentials bypass the entire real credential chain.
        session = boto3.Session(aws_access_key_id="testing", aws_secret_access_key="testing",
                                aws_session_token="testing", region_name=REGION)
        self.sts = session.client("sts")
        self.bedrock = session.client("bedrock-runtime", config=Config(
            retries={"total_max_attempts": 1, "mode": "standard"}))
        self.sts_stub = Stubber(self.sts)
        self.model_stub = Stubber(self.bedrock)
        self.sts_stub.activate()
        self.model_stub.activate()
        self.addCleanup(self.sts.close)
        self.addCleanup(self.bedrock.close)
        self.addCleanup(self.sts_stub.deactivate)
        self.addCleanup(self.model_stub.deactivate)
        self.session = Mock()
        self.session.get_credentials.return_value.get_frozen_credentials.return_value = SimpleNamespace(
            access_key="testing", secret_key="testing", token="testing")
        self.session.client.side_effect = lambda name, **kw: {"sts": self.sts,
                                                             "bedrock-runtime": self.bedrock}[name]
        self.patcher = patch("boto3.Session", return_value=self.session)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def assert_code(self, expected, function, *args):
        with self.assertRaises(ProviderError) as error:
            function(*args)
        self.assertEqual(error.exception.code, expected)
        self.assertNotIn("SECRET", str(error.exception))

    def test_real_sdk_shapes_explicit_timeouts_no_retries_and_pinned_endpoints(self):
        self.sts_stub.add_response("get_caller_identity", IDENTITY, {})
        self.model_stub.add_response("converse", RESPONSE, PAYLOAD)
        self.assertEqual(_sdk_call(PAYLOAD, 7)["usage"]["totalTokens"], 2)
        self.sts_stub.assert_no_pending_responses()
        self.model_stub.assert_no_pending_responses()
        for call in self.session.client.call_args_list:
            config = call.kwargs["config"]
            self.assertIsInstance(config, Config)
            self.assertEqual(config.retries, {"total_max_attempts": 1, "mode": "standard"})
            self.assertEqual((config.connect_timeout, config.read_timeout), (3, 7))
            self.assertTrue(config.ignore_configured_endpoint_urls)
            self.assertEqual(call.kwargs["aws_access_key_id"], "testing")
            self.assertEqual(call.kwargs["aws_session_token"], "testing")
            self.assertEqual(call.kwargs["endpoint_url"],
                             f"https://{call.args[0]}.{REGION}.amazonaws.com")

    def test_wrong_account_setup_role_and_user_identity_never_invoke_model(self):
        for identity in ({**IDENTITY, "Account": "802823597623"},
                         {**IDENTITY, "Arn": f"arn:aws:sts::{ACCOUNT_ID}:assumed-role/AccountFullAccessRole/x"},
                         {**IDENTITY, "Arn": f"arn:aws:iam::{ACCOUNT_ID}:user/setup"}):
            self.sts_stub.add_response("get_caller_identity", identity, {})
            self.assert_code("authentication", _sdk_call, PAYLOAD, 7)
        self.assertTrue(all(call.args[0] == "sts" for call in self.session.client.call_args_list))

    def test_service_failures_map_to_safe_codes_without_retry(self):
        for code, expected, status in (("AccessDeniedException", "authentication", 403),
                                       ("ThrottlingException", "rate_limit", 429),
                                       ("ValidationException", "invalid_request", 400),
                                       ("ModelTimeoutException", "timeout", 408),
                                       ("ServiceUnavailableException", "unavailable", 503)):
            self.sts_stub.add_response("get_caller_identity", IDENTITY, {})
            self.model_stub.add_client_error("converse", code, "SECRET", status,
                                             expected_params=PAYLOAD)
            self.assert_code(expected, _sdk_call, PAYLOAD, 7)
        self.sts_stub.assert_no_pending_responses()
        self.model_stub.assert_no_pending_responses()

    def test_missing_credentials_and_socket_timeout_do_not_leak_details(self):
        for error, expected in ((NoCredentialsError(), "authentication"),
                                (ReadTimeoutError(endpoint_url="SECRET"), "timeout")):
            self.session.client.side_effect = error
            self.assert_code(expected, _sdk_call, PAYLOAD, 7)

    def test_raw_http_body_capped_before_json_parsing_even_without_length(self):
        for headers, data, expected in (({}, b"{}", None),
                ({"content-length": "2"}, b"{}", None),
                ({"content-length": str(MAX_BYTES + 1)}, b"{}", "invalid_response"),
                ({}, b"x" * (MAX_BYTES + 1), "invalid_response"),
                ({"content-length": "3"}, b"{}", "invalid_response"),
                ({"content-type": "application/json"}, b'{"a":1,"a":2}', "invalid_response"),
                ({"content-type": "application/json"}, b'{"a":NaN}', "invalid_response"),
                ({"content-type": "application/json"}, b'{', "invalid_response"),
                ({"content-encoding": "gzip"}, b"{}", "invalid_response")):
            raw = Mock()
            raw.stream.return_value = (data[i:i+8192] for i in range(0, len(data), 8192))
            underlying = Mock()
            underlying.send.return_value = SimpleNamespace(raw=raw, headers=headers,
                                                             url="https://example.com", status_code=200)
            wrapper = _BoundedSession(underlying)
            req = SimpleNamespace(stream_output=False)
            if expected:
                self.assert_code(expected, wrapper.send, req)
            else:
                self.assertEqual(wrapper.send(req).content, data)
            self.assertTrue(req.stream_output)
            raw.close.assert_called_once()

    def test_bearer_token_and_missing_credentials_fail_before_sts(self):
        with patch.dict("os.environ", {"AWS_BEARER_TOKEN_BEDROCK": "SECRET"}):
            self.assert_code("authentication", _sdk_call, PAYLOAD, 7)
        self.session.client.assert_not_called()

        self.session.get_credentials.return_value = None
        self.assert_code("authentication", _sdk_call, PAYLOAD, 7)
        self.session.client.assert_not_called()

    def test_signed_sdk_http_path_uses_body_cap_and_no_retry(self):
        self.model_stub.deactivate()
        self.sts_stub.add_response("get_caller_identity", IDENTITY, {})
        raw = Mock()
        raw.stream.return_value = iter([json.dumps(RESPONSE).encode()])
        http = Mock()
        http.send.return_value = AWSResponse(
            "https://bedrock-runtime.ap-southeast-2.amazonaws.com", 200,
            {"content-type": "application/json"}, raw)
        self.bedrock._endpoint.http_session = http
        self.assertEqual(_sdk_call(PAYLOAD, 7)["output"], RESPONSE["output"])
        self.assertEqual(http.send.call_count, 1)
        sent = http.send.call_args.args[0]
        self.assertIn("Authorization", sent.headers)
        self.assertEqual(json.loads(sent.body)["inferenceConfig"]["maxTokens"], 16)

        self.sts_stub.add_response("get_caller_identity", IDENTITY, {})
        raw_error = Mock()
        raw_error.stream.return_value = iter([b'{"message":"SECRET"}'])
        http.send.return_value = AWSResponse(sent.url, 429,
            {"content-type": "application/json", "x-amzn-errortype": "ThrottlingException"}, raw_error)
        self.assert_code("rate_limit", _sdk_call, PAYLOAD, 7)
        self.assertEqual(http.send.call_count, 2)


if __name__ == "__main__":
    unittest.main()
