import json
import multiprocessing
import threading
import time
import unittest

from personal_dev_agent.adapters.models import (
    ContractError, FinalAnswer, ModelResponse, ProviderError, TokenUsage, ToolCall,
)
from personal_dev_agent.adapters.models.responses import FakeResponsesModel
from personal_dev_agent.agent.loop import run_job
from personal_dev_agent.agent.tools import FakeConnector
from personal_dev_agent.config import Settings


REPOSITORY = "owner/sandbox"


def settings(**overrides):
    return Settings(repositories=frozenset({REPOSITORY}), **overrides)


def proposed(call_id="call_1", name="inspect_repository", arguments=None, usage=None):
    arguments = {"repository": REPOSITORY} if arguments is None else arguments
    return ModelResponse("tool_calls", usage or TokenUsage(0, 0, "simulated"), "simulation",
                         tool_calls=(ToolCall(call_id, name, json.dumps(arguments)),))


def final(*, completed=(), usage=None):
    return ModelResponse("completed", usage or TokenUsage(0, 0, "simulated"), "simulation",
                         FinalAnswer("SIMULATION: finished", completed=completed))


class ScriptModel:
    def __init__(self, responses):
        self.responses = list(responses)

    def respond(self, request):
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class ErrorFeedbackModel:
    def respond(self, request):
        if request.messages[-1].role == "user":
            return proposed(name="unlisted_tool")
        result = json.loads(request.messages[-1].content)
        if result.get("ok") is not False or result.get("error") != "tool_not_enabled":
            raise ProviderError("invalid_request")
        return final()


class SlowModel:
    def __init__(self, delay=10):
        self.delay = delay

    def respond(self, request):
        time.sleep(self.delay)
        return proposed(f"call_{len(request.messages)}")


class SlowConnector(FakeConnector):
    def execute(self, name, arguments):
        time.sleep(10)
        return super().execute(name, arguments)


class FailingConnector(FakeConnector):
    def execute(self, name, arguments):
        raise RuntimeError("secret-connector-token")


class InvalidConnector(FakeConnector):
    def execute(self, name, arguments):
        return {"ok": True, "evidence": "secret-unverified-body", "secret": "credential"}


class AlternatingConnector(FakeConnector):
    def __init__(self):
        self.calls = 0

    def execute(self, name, arguments):
        self.calls += 1
        return {"ok": self.calls % 2 == 0, "evidence": "SIMULATION: alternating result"}


class LoopTests(unittest.TestCase):
    def run_offline(self, provider, **kwargs):
        return run_job("Inspect owner/sandbox", settings=kwargs.pop("settings", settings()),
                       provider=provider, **kwargs)

    def test_fake_model_completes_automatic_read_round_trip(self):
        result = self.run_offline(FakeResponsesModel())
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.iterations, 2)
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(result.answer.completed, ())
        self.assertEqual(result.report["simulated"][0]["call_id"], result.executions[0].call.call_id)
        self.assertEqual(result.report["completed"], [])
        self.assertTrue(result.executions[0].executed)
        self.assertTrue(result.executions[0].result["ok"])
        self.assertIn("SIMULATION:", result.executions[0].result["evidence"])
        self.assertGreater(result.accounted_tokens, 0)
        self.assertTrue(all(usage.source == "simulated" for usage in result.usage))

    def test_unknown_tool_error_is_returned_to_model_without_dispatch(self):
        result = self.run_offline(ErrorFeedbackModel())
        self.assertEqual(result.status, "completed")
        self.assertFalse(result.executions[0].executed)
        self.assertEqual(result.executions[0].result["error"], "tool_not_enabled")

    def test_missing_extra_wrong_type_and_out_of_scope_arguments_never_dispatch(self):
        invalid = ({}, {"repository": REPOSITORY, "extra": "no"}, {"repository": 3},
                   {"repository": "owner/other"}, {"repository": ""})
        for arguments in invalid:
            with self.subTest(arguments=arguments):
                result = self.run_offline(ScriptModel([proposed(arguments=arguments)]),
                    settings=settings(max_consecutive_tool_failures=1))
                self.assertEqual(result.status, "tool_failures")
                self.assertFalse(result.executions[0].executed)
                self.assertEqual(result.executions[0].result["error"], "invalid_arguments")

    def test_unoffered_known_tool_never_dispatches(self):
        call = proposed(name="create_draft_pr", arguments={"repository": REPOSITORY,
                        "branch": "agent/demo", "title": "demo"})
        result = self.run_offline(ScriptModel([call, final()]))
        self.assertFalse(result.executions[0].executed)
        self.assertEqual(result.executions[0].result["error"], "tool_not_enabled")

    def test_valid_write_proposal_stops_for_approval_without_execution(self):
        result = run_job("Create a draft PR for owner/sandbox", settings=settings(),
                         provider=FakeResponsesModel(), operations=("create_draft_pr",))
        self.assertEqual(result.status, "approval_required")
        self.assertFalse(result.executions[0].executed)
        self.assertEqual(result.executions[0].result["error"], "approval_required")

    def test_invalid_branch_is_rejected_before_approval(self):
        call = proposed(name="create_draft_pr", arguments={"repository": REPOSITORY,
                        "branch": "main", "title": "demo"})
        result = self.run_offline(ScriptModel([call]), operations=("create_draft_pr",),
                                 settings=settings(max_consecutive_tool_failures=1))
        self.assertEqual(result.status, "tool_failures")
        self.assertEqual(result.executions[0].result["error"], "invalid_arguments")

    def test_repeated_failures_stop_without_another_model_call(self):
        provider = ScriptModel([proposed("one"), proposed("two"), final()])
        result = self.run_offline(provider, connector=FailingConnector())
        self.assertEqual(result.status, "tool_failures")
        self.assertEqual(result.iterations, 2)
        self.assertEqual(len(result.executions), 2)
        self.assertNotIn("secret-connector-token", repr(result))

    def test_success_resets_consecutive_failure_count(self):
        provider = ScriptModel([proposed(str(i)) for i in range(4)] + [final()])
        result = self.run_offline(provider, connector=AlternatingConnector(),
                                 settings=settings(max_job_tokens=80_000, daily_token_limit=80_000))
        self.assertEqual(result.status, "completed")
        self.assertEqual([event.result["ok"] for event in result.executions], [False, True, False, True])

    def test_invalid_tool_output_is_sanitized(self):
        result = self.run_offline(ScriptModel([proposed(), final()]), connector=InvalidConnector())
        self.assertEqual(result.executions[0].result["error"], "invalid_tool_result")
        self.assertNotIn("secret-unverified-body", repr(result))

    def test_iteration_limit_does_not_dispatch_a_final_unconsumable_batch(self):
        result = self.run_offline(ScriptModel([proposed("one"), proposed("two")]),
                                 settings=settings(max_tool_iterations=2))
        self.assertEqual(result.status, "iteration_limit")
        self.assertEqual(result.iterations, 2)
        self.assertEqual(len(result.executions), 1)

    def test_tool_batch_over_remaining_budget_is_not_partially_executed(self):
        batch = ModelResponse("tool_calls", TokenUsage(0, 0, "simulated"), "simulation",
                              tool_calls=tuple(proposed(str(i)).tool_calls[0] for i in range(3)))
        result = self.run_offline(ScriptModel([batch]), settings=settings(max_tool_calls=2))
        self.assertEqual(result.status, "tool_limit")
        self.assertEqual(result.executions, ())

    def test_token_preflight_stops_before_first_provider_call(self):
        result = self.run_offline(ScriptModel([]), settings=settings(max_job_tokens=10,
                                 max_output_tokens=1))
        self.assertEqual(result.status, "token_limit")
        self.assertEqual(result.iterations, 0)

    def test_reported_token_overrun_stops_before_tool_dispatch(self):
        result = self.run_offline(ScriptModel([proposed(usage=TokenUsage(50_000, 1, "reported"))]))
        self.assertEqual(result.status, "token_limit")
        self.assertEqual(result.executions, ())

    def test_unknown_usage_and_live_mode_are_rejected(self):
        for response in (final(usage=TokenUsage()),
                         ModelResponse("completed", TokenUsage(1, 1, "reported"), "live", FinalAnswer("done"))):
            with self.subTest(response=response):
                result = self.run_offline(ScriptModel([response]))
                self.assertEqual(result.status, "invalid_response")
                self.assertIsNone(result.answer)

    def test_reused_call_id_cannot_execute_twice(self):
        result = self.run_offline(ScriptModel([proposed(), proposed()]))
        self.assertEqual(result.status, "invalid_response")
        self.assertEqual(len(result.executions), 1)

    def test_malformed_responses_and_errors_do_not_retry(self):
        for item, code in (({"secret": "raw-body"}, "invalid_response"),
                           (ContractError("secret-body"), "invalid_response"),
                           (ProviderError("rate_limit"), "rate_limit")):
            with self.subTest(code=code):
                result = self.run_offline(ScriptModel([item, final()]))
                self.assertEqual(result.status, "provider_error")
                self.assertEqual(result.error_code, code)
                self.assertEqual(result.iterations, 1)
                self.assertNotIn("secret-body", repr(result))

    def test_incomplete_or_invented_completion_is_not_success(self):
        incomplete = ModelResponse("incomplete", TokenUsage(0, 0, "simulated"), "simulation",
                                   FinalAnswer("SIMULATION: partial"))
        for response, status in ((incomplete, "incomplete"),
                                 (final(completed=("never-executed",)), "invalid_response")):
            with self.subTest(status=status):
                result = self.run_offline(ScriptModel([response]))
                self.assertEqual(result.status, status)
                self.assertIsNone(result.answer)

    def test_pre_cancelled_job_never_calls_provider(self):
        cancel = threading.Event()
        cancel.set()
        result = self.run_offline(ScriptModel([]), cancel=cancel)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.iterations, 0)

    def test_cancellation_interrupts_blocked_model_and_reaps_worker(self):
        existing = {child.pid for child in multiprocessing.active_children()}
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        started = time.monotonic()
        try:
            result = self.run_offline(SlowModel(), cancel=cancel)
        finally:
            timer.cancel()
            timer.join()
        self.assertEqual(result.status, "cancelled")
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual({child.pid for child in multiprocessing.active_children()}, existing)

    def test_model_and_tool_timeouts_interrupt_hanging_calls(self):
        cases = ((SlowModel(), FakeConnector()), (ScriptModel([proposed()]), SlowConnector()))
        for provider, connector in cases:
            with self.subTest(provider=type(provider).__name__):
                started = time.monotonic()
                result = self.run_offline(provider, connector=connector,
                                         settings=settings(tool_timeout_seconds=1, job_timeout_seconds=5))
                self.assertEqual(result.status, "timeout")
                self.assertLess(time.monotonic() - started, 3)

    def test_whole_job_deadline_applies_across_multiple_calls(self):
        result = self.run_offline(SlowModel(0.6),
                                 settings=settings(tool_timeout_seconds=1, job_timeout_seconds=1))
        self.assertEqual(result.status, "timeout")
        self.assertLessEqual(result.iterations, 2)


if __name__ == "__main__":
    unittest.main()
