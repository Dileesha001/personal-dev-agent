from dataclasses import FrozenInstanceError
import io
import json
import unittest
from unittest.mock import Mock, patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.adapters.models import (
    ContractError, FinalAnswer, Message, ModelAdapter, ModelRequest, ModelResponse,
    ProviderError, TokenUsage, ToolCall, ToolDefinition, call_model,
)
from personal_dev_agent.adapters.models.mock import MockModel
from personal_dev_agent.adapters.models.responses import FakeResponsesModel, ResponsesModel
from personal_dev_agent.agent.loop import reply
from personal_dev_agent.agent.tools import CATALOGUE, FakeConnector
from personal_dev_agent.config import load_settings


REPOSITORY = "owner/sandbox"


class FixedModel:
    """Picklable offline test adapter for the spawned runner."""
    def __init__(self, response):
        self.response = response

    def respond(self, request):
        return self.response


def request(prompt="Inspect owner/sandbox", *, messages=None, operations=("inspect_repository",)):
    tools = []
    for operation in operations:
        definition = CATALOGUE[operation].definition({REPOSITORY})
        tools.append(ToolDefinition(definition["name"], definition["description"],
                                    json.dumps(definition["parameters"])))
    return ModelRequest(messages or (Message("user", prompt),), tuple(tools))


class ProviderContractTests(unittest.TestCase):
    def test_offline_adapters_share_contract_and_do_not_execute_tools(self):
        job = request()
        with patch("urllib.request.urlopen") as network, \
                patch.object(FakeConnector, "execute") as executor:
            for adapter in (MockModel(), FakeResponsesModel()):
                with self.subTest(adapter=type(adapter).__name__):
                    self.assertIsInstance(adapter, ModelAdapter)
                    result = call_model(adapter, job)
                    self.assertIsInstance(result, ModelResponse)
                    self.assertEqual(result.mode, "simulation")
                    self.assertEqual(result.usage.source, "simulated")
                    self.assertEqual(result.usage.total_tokens, 0)
            network.assert_not_called()
            executor.assert_not_called()

    def test_mock_uses_latest_user_message_and_preserves_chat_text(self):
        job = ModelRequest((Message("system", "Instructions"), Message("user", "old"),
                            Message("assistant", "Earlier answer"), Message("user", "new")))
        result = call_model(MockModel(), job)
        self.assertEqual(result.answer.text, "[offline mock] Received: new")
        self.assertEqual(reply("hello", settings=load_settings({})), "[offline mock] Received: hello")

    def test_manual_simulated_tool_round_trip_preserves_evidence_ids(self):
        adapter = FakeResponsesModel()
        first = request()
        proposed = call_model(adapter, first)
        self.assertEqual(proposed.status, "tool_calls")
        call = proposed.tool_calls[0]
        self.assertEqual(call.name, "inspect_repository")
        self.assertEqual(call.arguments, {"repository": REPOSITORY})
        # Contract tests explicitly dispatch the simulation; the provider never does.
        result = FakeConnector().execute(call.name, call.arguments)
        followup = request(messages=first.messages + (
            Message("assistant", tool_calls=proposed.tool_calls),
            Message("tool", json.dumps(result), call_id=call.call_id),
        ))
        final = call_model(adapter, followup)
        self.assertEqual(final.status, "completed")
        self.assertEqual(final.answer.completed, (call.call_id,))
        self.assertTrue(final.answer.text.startswith("SIMULATION:"))

    def test_failed_or_non_simulated_tool_results_are_not_claimed_complete(self):
        first = request()
        proposed = call_model(FakeResponsesModel(), first)
        call = proposed.tool_calls[0]
        for result in ({"ok": False, "evidence": "SIMULATION: failed"},
                       {"ok": True, "evidence": "unverified real work"},
                       {"ok": "true", "evidence": "SIMULATION: invalid status"}):
            with self.subTest(result=result):
                job = request(messages=first.messages + (
                    Message("assistant", tool_calls=proposed.tool_calls),
                    Message("tool", json.dumps(result), call_id=call.call_id),
                ))
                final = call_model(FakeResponsesModel(), job)
                self.assertEqual(final.answer.completed, ())
                self.assertTrue(final.answer.questions)

    def test_missing_tools_and_ambiguous_repository_only_produce_questions(self):
        for job in (ModelRequest((Message("user", "inspect owner/sandbox"),)),
                    request("inspect a repository"), request("inspect owner/sandbox-other"),
                    request("create a draft PR for owner/sandbox")):
            with self.subTest(job=job):
                final = call_model(FakeResponsesModel(), job)
                self.assertEqual(final.tool_calls, ())
                self.assertTrue(final.answer.questions)

    def test_draft_proposal_is_simulated_and_has_fresh_call_ids(self):
        first = request("Create a draft PR for OWNER/SANDBOX.", operations=("create_draft_pr",))
        proposed = call_model(FakeResponsesModel(), first)
        call = proposed.tool_calls[0]
        self.assertEqual(call.arguments["branch"], "agent/demo")
        self.assertEqual(call.arguments["repository"], REPOSITORY)
        history = first.messages + (
            Message("assistant", tool_calls=proposed.tool_calls),
            Message("tool", '{"ok":false}', call_id=call.call_id),
            Message("user", "Create a draft PR for owner/sandbox"),
        )
        second = call_model(FakeResponsesModel(), request(messages=history, operations=("create_draft_pr",)))
        self.assertNotEqual(second.tool_calls[0].call_id, call.call_id)

    def test_tool_arguments_are_strict_json_and_are_not_mutable(self):
        for raw in ('{"secret":"value", "secret":"other"}', '[1]', 'invalid-secret-value',
                    '{"x":NaN}', '{"x":1e999}', '{"x":{"a":1,"a":2}}'):
            with self.subTest(raw=raw), self.assertRaises(ContractError) as caught:
                ToolCall("call_1", "inspect_repository", raw)
            self.assertNotIn("secret", str(caught.exception))
        call = ToolCall("call_1", "inspect_repository", '{"nested":{"value":1}}')
        arguments = call.arguments
        arguments["nested"]["value"] = 99
        self.assertEqual(call.arguments["nested"]["value"], 1)
        with self.assertRaises(FrozenInstanceError):
            call.name = "other"

    def test_history_rejects_missing_duplicate_and_unmatched_results(self):
        user = Message("user", "hello")
        call = ToolCall("call_1", "inspect_repository", "{}")
        assistant = Message("assistant", tool_calls=(call,))
        result = Message("tool", '{"ok":true}', call_id="call_1")
        for messages in ((user, result), (user, assistant), (user, assistant, user),
                         (user, assistant, result, result),
                         (user, assistant, result, assistant, result)):
            with self.subTest(messages=messages), self.assertRaises(ContractError):
                ModelRequest(messages)

    def test_usage_distinguishes_unknown_simulated_and_reported(self):
        self.assertIsNone(TokenUsage().total_tokens)
        self.assertEqual(TokenUsage(5, 3, "reported").total_tokens, 8)
        self.assertEqual(TokenUsage(0, 0, "simulated").total_tokens, 0)
        for args in ((-1, 0, "reported"), (True, 0, "reported"), (None, 1, "reported"),
                     (0, 0, "unknown")):
            with self.subTest(args=args), self.assertRaises(ContractError):
                TokenUsage(*args)

    def test_response_variants_cannot_mix_final_answers_and_calls(self):
        usage = TokenUsage(0, 0, "simulated")
        call = ToolCall("call_1", "inspect_repository", "{}")
        for values in (
            {"status": "completed"},
            {"status": "tool_calls"},
            {"status": "completed", "answer": FinalAnswer("done"), "tool_calls": (call,)},
            {"status": "tool_calls", "tool_calls": (call, call)},
            {"status": "incomplete", "tool_calls": (call,)},
        ):
            with self.subTest(values=values), self.assertRaises(ContractError):
                ModelResponse(usage=usage, mode="simulation", **values)
        with self.assertRaises(ContractError):
            ModelResponse("completed", usage, "live", FinalAnswer("done"))

    def test_safe_failure_mapping_does_not_retry_or_echo_provider_errors(self):
        for error, code in ((TimeoutError("secret-timeout"), "timeout"),
                            (RuntimeError("secret-token"), "unavailable"),
                            (ContractError("secret-response"), "invalid_response"),
                            (ProviderError("rate_limit"), "rate_limit"),
                            (ProviderError("authentication"), "authentication")):
            provider = Mock()
            provider.respond.side_effect = error
            with self.subTest(code=code), self.assertRaises(ProviderError) as caught:
                call_model(provider, request())
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn("secret", str(caught.exception))
            provider.respond.assert_called_once()
        provider = Mock()
        provider.respond.return_value = {"raw": "secret-response"}
        with self.assertRaises(ProviderError) as caught:
            call_model(provider, request())
        self.assertEqual(caught.exception.code, "invalid_response")

    def test_invalid_request_does_not_call_provider(self):
        provider = Mock()
        with self.assertRaises(ProviderError) as caught:
            call_model(provider, "secret-invalid-input")
        self.assertEqual(caught.exception.code, "invalid_request")
        provider.respond.assert_not_called()

    def test_incomplete_output_is_not_presented_as_success(self):
        incomplete = ModelResponse("incomplete", TokenUsage(1, 2, "reported"), "simulation",
                                   FinalAnswer("partial output"))
        with patch("personal_dev_agent.agent.loop.MockModel") as provider:
            provider.return_value = FixedModel(incomplete)
            with self.assertRaises(ProviderError) as caught:
                reply("hello", settings=load_settings({}))
            self.assertEqual(caught.exception.code, "incomplete")

    def test_live_placeholder_stays_disabled_and_cli_errors_are_clean(self):
        with patch.dict("os.environ", {}, clear=True), patch("urllib.request.urlopen") as network:
            with self.assertRaises(ProviderError) as caught:
                ResponsesModel()
            self.assertEqual(caught.exception.code, "disabled")
            network.assert_not_called()
            with patch("sys.argv", ["personal_dev_agent", "--message", ""]), \
                    patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit) as exit_error:
                    main()
                self.assertEqual(exit_error.exception.code, 1)
                self.assertIn("Model request is invalid", stderr.getvalue())
                self.assertNotIn("Traceback", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
