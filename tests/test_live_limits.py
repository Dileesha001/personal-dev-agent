"""Offline admission, accounting, replay, kill-switch and live-loop checks."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import multiprocessing
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from personal_dev_agent.adapters.models import (
    FinalAnswer, Message, ModelRequest, ModelResponse, ProviderError, TokenUsage,
    ToolCall, ToolDefinition,
)
from personal_dev_agent.adapters.models.bedrock import ACCOUNT_ID, MODEL_ID, REGION, encode_request
from personal_dev_agent.adapters.models.bedrock_transport import BedrockTransport, _invoke
from personal_dev_agent.live.jobs import LiveTool, run_live_job
from personal_dev_agent.live.limits import (
    JobStop, LimitError, LimitedModel, LiveLimits, Permit, SHUTDOWN, UsageLedger,
)


def funding(now):
    return {"account_id": ACCOUNT_ID, "region": REGION, "model_id": MODEL_ID,
            "plan": "FREE", "status": "ACTIVE", "model_available": True,
            "credit_coverage_confirmed": True, "remaining_usd": 200,
            "observed_at": now, "expires_at": now + 900}


def request():
    return ModelRequest((Message("user", "hello"),), max_output_tokens=128)


def final(input_tokens=50, output_tokens=5):
    return ModelResponse("completed", TokenUsage(input_tokens, output_tokens, "reported"),
                         "live", answer=FinalAnswer("Evidence checked"))


def hanging_worker(connection, payload, timeout):
    time.sleep(60)


class LimitsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = time.time()
        self.ledger = UsageLedger(Path(self.temp.name) / "usage.db", clock=lambda: self.now)

    def enable(self, limits=None):
        self.ledger.authorize(funding(self.now), limits)

    def assert_limit(self, code, function, *args):
        with self.assertRaises(LimitError) as caught:
            function(*args)
        self.assertEqual(str(caught.exception), code)

    def test_default_disable_and_missing_or_wrong_funding(self):
        self.assert_limit("live_disabled", self.ledger.start_job, "a")
        for change in ({"account_id": "802823597623"}, {"region": "us-east-1"},
                       {"remaining_usd": 0}, {"plan": "PAID"}, {"status": "EXPIRED"},
                       {"model_available": False}, {"credit_coverage_confirmed": False},
                       {"observed_at": self.now-901}, {"remaining_usd": float("nan")}):
            self.assert_limit("funding_unavailable", self.ledger.authorize, {**funding(self.now), **change})
        self.assert_limit("funding_unavailable", self.ledger.authorize, {})

    def test_limits_are_validated_for_direct_construction(self):
        for kwargs in ({"output_tokens": True}, {"job_tokens": 0}, {"iterations": 51},
                       {"daily_tokens": 1}, {"daily_microusd": 100001}):
            with self.assertRaises(LimitError):
                LiveLimits(**kwargs)

    def test_reserve_then_settle_records_actual_and_releases_difference(self):
        self.enable()
        job = self.ledger.start_job("a")
        call = self.ledger.reserve(job, request())
        before = self.ledger.report()["calls"][0]
        self.assertGreater(before["charged_tokens"], 4096)
        self.ledger.dispatch(job, call, encode_request(request()))
        self.ledger.settle(call, final())
        after = self.ledger.report()["calls"][0]
        self.assertEqual(after["charged_tokens"], 55)
        self.assertEqual(after["usage_source"], "reported")
        self.assertLess(after["charged_microusd"], before["charged_microusd"])
        self.ledger.finish_job(job)

    def test_errors_unknown_usage_and_restart_retain_full_reservations(self):
        self.enable()
        job = self.ledger.start_job("a")
        call = self.ledger.reserve(job, request())
        before = self.ledger.report()["calls"][0]["charged_tokens"]
        self.ledger.settle(call, error_code="timeout")
        self.assertEqual(self.ledger.report()["calls"][0]["charged_tokens"], before)
        self.assertEqual(self.ledger.report()["calls"][0]["state"], "uncertain")
        other = UsageLedger(self.ledger.path, clock=lambda: self.now)
        self.assert_limit("concurrency_limit", other.start_job, "b")

    def test_crashed_unresolved_call_blocks_replay_and_slot_release(self):
        self.enable()
        job = self.ledger.start_job("a")
        self.ledger.reserve(job, request())
        self.assert_limit("call_unresolved", self.ledger.reserve, job, request())
        self.assert_limit("call_unresolved", self.ledger.finish_job, job)
        self.assert_limit("request_already_started", self.ledger.start_job, "a")

    def test_permit_is_payload_bound_and_single_use(self):
        self.enable()
        job = self.ledger.start_job("a")
        call = self.ledger.reserve(job, request())
        payload = encode_request(request())
        self.assert_limit("dispatch_denied", self.ledger.dispatch, job, call, {**payload, "modelId": "other"})
        self.ledger.dispatch(job, call, payload)
        self.assert_limit("dispatch_denied", self.ledger.dispatch, job, call, payload)

    def test_shared_database_atomic_concurrency(self):
        self.enable()
        barrier = threading.Barrier(2)
        def start(key):
            ledger = UsageLedger(self.ledger.path, clock=lambda: self.now)
            barrier.wait()
            try:
                return ledger.start_job(key)
            except LimitError as error:
                return str(error)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(start, ("a", "b")))
        self.assertEqual(results.count("concurrency_limit"), 1)

    def test_output_job_daily_cost_and_iteration_limits_before_provider(self):
        cases = [(replace(LiveLimits(), output_tokens=1), "output_limit"),
                 (replace(LiveLimits(), job_tokens=2000), "job_token_limit"),
                 (replace(LiveLimits(), job_tokens=2000, daily_tokens=2000), "job_token_limit"),
                 (replace(LiveLimits(), daily_microusd=1), "cost_limit")]
        for index, (limits, code) in enumerate(cases):
            ledger = UsageLedger(Path(self.temp.name)/f"{index}.db", clock=lambda: self.now)
            ledger.authorize(funding(self.now), limits)
            job = ledger.start_job(str(index))
            model = Mock()
            self.assert_limit(code, LimitedModel(ledger, job, model=model).respond, request())
            model.respond.assert_not_called()
        # Daily totals survive job closure and re-authorization.
        limits = replace(LiveLimits(), job_tokens=6000, daily_tokens=6000, iterations=1)
        self.enable(limits)
        job = self.ledger.start_job("day1")
        call = self.ledger.reserve(job, request())
        self.ledger.settle(call, error_code="timeout")
        self.assert_limit("iteration_limit", self.ledger.reserve, job, request())
        self.ledger.finish_job(job)
        self.enable(limits)
        job = self.ledger.start_job("day2")
        self.assert_limit("daily_token_limit", self.ledger.reserve, job, request())

    def test_kill_switch_expiry_shutdown_and_funding_staleness_prevent_dispatch(self):
        self.enable()
        job = self.ledger.start_job("a")
        call = self.ledger.reserve(job, request())
        stop = JobStop(self.ledger, job)
        self.assertFalse(stop.is_set())
        other = UsageLedger(self.ledger.path, clock=lambda: self.now)
        other.disable()
        self.assertTrue(stop.is_set())
        self.assert_limit("live_disabled", self.ledger.dispatch, job, call, encode_request(request()))
        self.ledger.settle(call, error_code="disabled")
        self.ledger.finish_job(job)
        self.enable()
        job = self.ledger.start_job("b")
        self.now += 301
        self.assert_limit("job_expired", self.ledger.check, job)
        self.now += 601
        self.assert_limit("funding_unavailable", self.ledger.start_job, "c")
        self.now = SHUTDOWN
        self.assert_limit("funding_unavailable", self.ledger.authorize, funding(self.now))

    def test_actual_usage_overrun_is_recorded_and_disables_future_requests(self):
        self.enable()
        job = self.ledger.start_job("a")
        model = Mock()
        model.respond.return_value = final(20000, 5)
        self.assert_limit("live_disabled", LimitedModel(self.ledger, job, model=model).respond, request())
        report = self.ledger.report()
        self.assertFalse(report["enabled"])
        self.assertEqual(report["calls"][0]["charged_tokens"], 20005)

    def test_no_bare_transport_enable_can_bypass_admission(self):
        with patch("personal_dev_agent.adapters.models.bedrock_transport._invoke") as invoke:
            with self.assertRaises(ProviderError) as caught:
                BedrockTransport(enabled=True).converse(encode_request(request()), 1)
            self.assertEqual(caught.exception.code, "disabled")
            invoke.assert_not_called()

    def test_model_failure_and_missing_usage_are_charged_once_without_retries(self):
        self.enable()
        job = self.ledger.start_job("a")
        model = Mock()
        model.respond.side_effect = ProviderError("timeout")
        with self.assertRaises(ProviderError):
            LimitedModel(self.ledger, job, model=model).respond(request())
        self.assertEqual(model.respond.call_count, 1)
        self.assertEqual(len(self.ledger.report()["calls"]), 1)
        self.assertEqual(self.ledger.report()["calls"][0]["usage_source"], "unknown")
        model.respond.side_effect = None
        model.respond.return_value = ModelResponse("completed", TokenUsage(), "live", answer=FinalAnswer("x"))
        self.assert_limit("usage_unknown", LimitedModel(self.ledger, job, model=model).respond, request())
        self.assertEqual(self.ledger.report()["calls"][1]["state"], "uncertain")

    def test_transport_consumes_exact_permit_before_network(self):
        self.enable()
        job = self.ledger.start_job("a")
        call = self.ledger.reserve(job, request())
        transport = BedrockTransport(enabled=True, admission=Permit(self.ledger, job, call))
        with patch("personal_dev_agent.adapters.models.bedrock_transport._invoke", return_value={}) as invoke:
            transport.converse(encode_request(request()), 1)
            self.assertEqual(invoke.call_count, 1)
            self.assert_limit("dispatch_denied", transport.converse, encode_request(request()), 1)
            self.assertEqual(invoke.call_count, 1)

    def test_live_loop_validates_tool_arguments_and_respects_tool_batch_limit(self):
        self.enable(replace(LiveLimits(), tool_calls=1))
        definition = ToolDefinition("read_file", "Read one allowed path", '{"type":"object"}')
        execute = Mock(return_value={"ok": True})
        def validate(args):
            if args != {"path": "slug.py"}:
                raise ValueError
        tool = LiveTool(definition, validate, execute)
        model = Mock()
        model.respond.side_effect = [
            ModelResponse("tool_calls", TokenUsage(10, 5, "reported"), "live",
                          tool_calls=(ToolCall("a", "read_file", '{"path":"other.py"}'),)), final()]
        result = run_live_job(self.ledger, "loop", "Read slug.py", (tool,), model=model)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["executions"][0]["result"]["error"], "invalid_arguments")
        execute.assert_not_called()

    def test_complete_tool_batch_is_refused_before_any_execution(self):
        self.enable(replace(LiveLimits(), tool_calls=1))
        definition = ToolDefinition("read", "Read context", '{"type":"object"}')
        execute = Mock(return_value={"ok": True})
        model = Mock()
        model.respond.return_value = ModelResponse("tool_calls", TokenUsage(10, 5, "reported"),
            "live", tool_calls=(ToolCall("a", "read", '{}'), ToolCall("b", "read", '{}')))
        result = run_live_job(self.ledger, "batch", "Read context", (LiveTool(definition, lambda a: None, execute),), model=model)
        self.assertEqual((result["status"], result["error"]), ("blocked", "tool_limit"))
        execute.assert_not_called()

    def test_unknown_or_malformed_model_result_never_frees_uncertain_usage(self):
        self.enable()
        job = self.ledger.start_job("invalid")
        model = Mock()
        model.respond.return_value = {"answer": "not a contract response"}
        with self.assertRaises(ProviderError) as error:
            LimitedModel(self.ledger, job, model=model).respond(request())
        self.assertEqual(error.exception.code, "invalid_response")
        row = self.ledger.report()["calls"][0]
        self.assertEqual(row["state"], "uncertain")
        self.assertGreater(row["charged_tokens"], 4096)

    def test_durable_kill_switch_interrupts_and_reaps_active_transport_process(self):
        self.enable()
        job = self.ledger.start_job("kill-running")
        before = {child.pid for child in multiprocessing.active_children()}
        other = UsageLedger(self.ledger.path, clock=lambda: self.now)
        timer = threading.Timer(0.2, other.disable)
        timer.start()
        started = time.monotonic()
        try:
            with self.assertRaises(ProviderError) as error:
                _invoke({}, 5, JobStop(self.ledger, job), hanging_worker)
            self.assertEqual(error.exception.code, "disabled")
        finally:
            timer.join()
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual({child.pid for child in multiprocessing.active_children()}, before)

    def test_allowance_window_does_not_reset_at_utc_midnight(self):
        self.now = (int(self.now) // 86400 + 1) * 86400 - 10
        self.enable(replace(LiveLimits(), daily_microusd=1000))
        job = self.ledger.start_job("before-midnight")
        call = self.ledger.reserve(job, request())
        self.ledger.settle(call, error_code="timeout")
        self.ledger.finish_job(job)
        self.now += 20
        job = self.ledger.start_job("after-midnight")
        self.assert_limit("cost_limit", self.ledger.reserve, job, request())


if __name__ == "__main__":
    unittest.main()
