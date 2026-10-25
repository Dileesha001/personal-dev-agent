"""Dependency-free Bedrock contract and process-boundary tests; no AWS calls."""
import json
import multiprocessing
import threading
import time
import unittest
from unittest.mock import Mock, patch

from personal_dev_agent.adapters.models import (
    BedrockModel, Message, ModelRequest, ProviderError, ToolCall, ToolDefinition, call_model,
)
from personal_dev_agent.adapters.models.bedrock import (
    MAX_BYTES, MODEL_ID, decode_response, encode_request,
)
from personal_dev_agent.adapters.models.bedrock_transport import BedrockTransport, _invoke


def request(**kwargs):
    return ModelRequest(kwargs.pop("messages", (Message("user", "Inspect repository"),)),
                        tools=(ToolDefinition("inspect", "Read context", '{"type":"object"}'),),
                        **kwargs)


def response(blocks=None, stop="end_turn", usage=None):
    return {"output": {"message": {"role": "assistant", "content": blocks or [{"text": "Done"}]}},
            "stopReason": stop, "usage": usage or {"inputTokens": 12, "outputTokens": 3,
                                                     "totalTokens": 15}}


def tool_block(call_id="call_1", name="inspect", arguments=None):
    return {"toolUse": {"toolUseId": call_id, "name": name, "input": arguments or {"path": "a.py"}}}


def hanging_worker(connection, payload, timeout):
    time.sleep(60)


def result_worker(connection, payload, timeout):
    connection.send_bytes(json.dumps({"result": response()}).encode())
    connection.close()


def error_worker(connection, payload, timeout):
    connection.send_bytes(b'{"error":"authentication"}')
    connection.close()


class BedrockTests(unittest.TestCase):
    def assert_code(self, code, function, *args):
        with self.assertRaises(ProviderError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn("SECRET", str(caught.exception))

    def test_default_is_disabled_without_transport_or_credentials(self):
        with patch("personal_dev_agent.adapters.models.bedrock_transport._invoke") as invoke:
            self.assert_code("disabled", call_model, BedrockModel(), request())
            invoke.assert_not_called()

    def test_explicit_transport_cannot_change_model_or_use_invalid_deadline(self):
        transport = BedrockTransport(enabled=True)
        with patch("personal_dev_agent.adapters.models.bedrock_transport._invoke") as invoke:
            for payload, timeout in (({"modelId": "other"}, 1), ({"modelId": MODEL_ID}, True),
                                     ({"modelId": MODEL_ID}, 301)):
                self.assert_code("invalid_request", transport.converse, payload, timeout)
            invoke.assert_not_called()

    def test_completed_response_and_measured_usage(self):
        transport = Mock()
        transport.converse.return_value = response()
        result = call_model(BedrockModel(transport), request(max_output_tokens=30, timeout_seconds=7))
        self.assertEqual((result.status, result.mode, result.answer.text), ("completed", "live", "Done"))
        self.assertEqual(result.usage.total_tokens, 15)
        payload, timeout = transport.converse.call_args.args
        self.assertEqual(payload["modelId"], MODEL_ID)
        self.assertEqual(payload["inferenceConfig"], {"maxTokens": 30})
        self.assertEqual(timeout, 7)
        self.assertNotIn("system", payload)

    def test_tool_roundtrip_serializes_system_and_correlated_results(self):
        job = request()
        first = decode_response(response([{"text": "Checking"}, tool_block(), tool_block("call_2")],
                                         "tool_use"), job)
        self.assertIsNone(first.answer)
        self.assertEqual(len(first.tool_calls), 2)
        messages = (Message("system", "Instructions"), *job.messages,
                    Message("assistant", tool_calls=first.tool_calls),
                    Message("tool", '{"ok":true}', call_id="call_1"),
                    Message("tool", '{"ok":false}', call_id="call_2"))
        payload = encode_request(request(messages=messages))
        self.assertEqual(payload["system"], [{"text": "Instructions"}])
        self.assertEqual([m["role"] for m in payload["messages"]], ["user", "assistant", "user"])
        results = payload["messages"][-1]["content"]
        self.assertEqual([r["toolResult"]["toolUseId"] for r in results], ["call_1", "call_2"])
        self.assertEqual([r["toolResult"]["status"] for r in results], ["success", "error"])
        final = decode_response(response(), request(messages=messages))
        self.assertEqual(final.answer.completed, ())

    def test_invalid_requests_never_reach_transport(self):
        transport = Mock()
        model = BedrockModel(transport)
        self.assert_code("invalid_request", model.respond, "SECRET")
        self.assert_code("invalid_request", model.respond,
                         request(messages=(Message("user", "Hi"), Message("system", "SECRET"),
                                           Message("user", "next"))))
        self.assert_code("invalid_request", model.respond,
                         request(messages=(Message("user", "x" * MAX_BYTES),)))
        transport.converse.assert_not_called()

    def test_unknown_missing_or_mixed_response_shapes_fail_closed(self):
        bad = [None, {}, response([{"image": {}}]), response([{"text": 3}]),
               response([{"text": "x", "toolUse": {}}]), response(stop="unknown"),
               response([tool_block()]), response(stop="tool_use"),
               response([tool_block(name="unoffered")], "tool_use"),
               response([tool_block(), tool_block()], "tool_use")]
        for raw in bad:
            with self.subTest(raw=raw):
                self.assert_code("invalid_response", decode_response, raw, request())

    def test_reused_tool_call_ids_are_rejected(self):
        job = request(messages=(Message("user", "Hi"),
                      Message("assistant", tool_calls=(ToolCall("call_1", "inspect", '{}'),)),
                      Message("tool", '{}', call_id="call_1")))
        self.assert_code("invalid_response", decode_response,
                         response([tool_block()], "tool_use"), job)

    def test_usage_missing_is_unknown_not_zero_and_bad_counts_are_rejected(self):
        raw = response()
        del raw["usage"]
        result = decode_response(raw, request())
        self.assertEqual(result.usage.source, "unknown")
        self.assertIsNone(result.usage.total_tokens)
        for usage in ({"inputTokens": True, "outputTokens": 1},
                      {"inputTokens": 2}, {"inputTokens": -1, "outputTokens": 1},
                      {"inputTokens": 2, "outputTokens": 1, "totalTokens": 99}):
            self.assert_code("invalid_response", decode_response, response(usage=usage), request())

    def test_incomplete_responses_preserve_usage_and_never_propose_calls(self):
        for stop in ("max_tokens", "model_context_window_exceeded", "content_filtered",
                     "guardrail_intervened", "malformed_model_output", "malformed_tool_use"):
            result = decode_response(response([{"text": "Partial"}, tool_block()], stop), request())
            self.assertEqual(result.status, "incomplete")
            self.assertEqual(result.tool_calls, ())
            self.assertEqual(result.usage.total_tokens, 15)

    def test_utf8_response_cap_and_nonfinite_tool_input(self):
        for raw in (response([{"text": "a" * MAX_BYTES}]),
                    response([{"text": "\u20ac" * (MAX_BYTES // 2)}]),
                    response([tool_block(arguments={"x": float("nan")})], "tool_use")):
            self.assert_code("invalid_response", decode_response, raw, request())

    def test_truncated_tool_arguments_and_actual_output_overrun_preserve_usage(self):
        raw = response([{"toolUse": {"input": "partial JSON"}}], "max_tokens")
        result = decode_response(raw, request())
        self.assertEqual((result.status, result.tool_calls, result.usage.total_tokens),
                         ("incomplete", (), 15))
        result = decode_response(response([tool_block()], "tool_use"), request(max_output_tokens=1))
        self.assertEqual((result.status, result.tool_calls, result.usage.output_tokens),
                         ("incomplete", (), 3))

    def test_cancellation_during_call_reaps_child(self):
        before = {p.pid for p in multiprocessing.active_children()}
        cancel = threading.Event()
        timer = threading.Timer(0.15, cancel.set)
        timer.start()
        try:
            self.assert_code("disabled", _invoke, {}, 5, cancel, hanging_worker)
        finally:
            timer.join()
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_transport_errors_are_safe_and_never_retried(self):
        for error, expected in ((ProviderError("authentication"), "authentication"),
                                (TimeoutError("SECRET"), "timeout"),
                                (RuntimeError("SECRET"), "unavailable")):
            transport = Mock()
            transport.converse.side_effect = error
            self.assert_code(expected, call_model, BedrockModel(transport), request())
            self.assertEqual(transport.converse.call_count, 1)

    def test_deadline_reaps_blocked_child_and_success_and_error_close_cleanly(self):
        before = {p.pid for p in multiprocessing.active_children()}
        started = time.monotonic()
        self.assert_code("timeout", _invoke, {}, 0.2, None, hanging_worker)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(_invoke({}, 5, None, result_worker)["stopReason"], "end_turn")
        self.assert_code("authentication", _invoke, {}, 5, None, error_worker)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_cancellation_prevents_dispatch(self):
        cancel = threading.Event()
        cancel.set()
        transport = BedrockTransport(enabled=True, cancel=cancel)
        with patch("personal_dev_agent.adapters.models.bedrock_transport._invoke") as invoke:
            self.assert_code("disabled", transport.converse, {"modelId": MODEL_ID}, 1)
            invoke.assert_not_called()


if __name__ == "__main__":
    unittest.main()
