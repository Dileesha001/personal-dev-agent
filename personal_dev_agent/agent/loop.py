"""Bounded offline orchestration with optional durable checkpoints."""
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
import json
import math
import time

from personal_dev_agent.adapters.models.contract import (
    ContractError, FinalAnswer, Message, ModelAdapter, ModelRequest, ModelResponse,
    ProviderError, TokenUsage, ToolCall, ToolDefinition, json_object,
)
from personal_dev_agent.adapters.models.mock import MockModel
from personal_dev_agent.adapters.models.ollama import OllamaModel
from personal_dev_agent.agent.instructions import INSTRUCTIONS, instructions_for_settings
from personal_dev_agent.agent.runner import CallFailed, CallStopped, OfflineRunner
from personal_dev_agent.agent.tools import CATALOGUE, FakeConnector
from personal_dev_agent.agent.evidence import validate_result
from personal_dev_agent.agent.reports import build_report, render_report
from personal_dev_agent.config import Settings, load_settings


@dataclass(frozen=True)
class ToolExecution:
    call: ToolCall
    result_json: str
    executed: bool

    @property
    def result(self):
        return json_object(self.result_json)


@dataclass(frozen=True)
class JobResult:
    status: str
    messages: tuple[Message, ...]
    executions: tuple[ToolExecution, ...] = ()
    answer: FinalAnswer | None = None
    iterations: int = 0
    tool_calls: int = 0
    accounted_tokens: int = 0
    usage: tuple[TokenUsage, ...] = ()
    error_code: str | None = None
    mode: str = "simulation"
    report_json: str | None = None

    @property
    def report(self):
        return None if self.report_json is None else json.loads(self.report_json)


def _request_size(messages, definitions):
    # Conservative offline accounting units, not a provider tokenizer.
    size = 256
    for message in messages:
        size += 32 + len(message.content.encode("utf-8"))
        for call in message.tool_calls:
            size += 32 + len((call.call_id + call.name + call.arguments_json).encode("utf-8"))
    for tool in definitions:
        size += len((tool.name + tool.description + tool.parameters_json).encode("utf-8"))
    return size


def _response_size(response):
    text = ""
    if response.answer is not None:
        text = response.answer.text + "".join(
            response.answer.completed + response.answer.planned + response.answer.questions)
    for call in response.tool_calls:
        text += call.call_id + call.name + call.arguments_json
    return len(text.encode("utf-8"))


def run_job(message: str, *, settings: Settings | None = None,
            provider: ModelAdapter | None = None, connector: FakeConnector | None = None,
            operations: tuple[str, ...] | None = None, cancel=None,
            checkpoint: Callable[[JobResult, ToolCall | None], None] | None = None,
            registry=None, memory_store=None, recent_messages: tuple[Message, ...] = ()) -> JobResult:
    """Run an offline job with validated tools and no live connector integration.

    Injected adapters/connectors are trusted application code, never repository
    content. They must be picklable on Windows. No shell/code executor is offered.
    """
    settings = load_settings() if settings is None else settings
    messages, executions, usages = [], [], []
    iterations = attempts = accounted = failures = 0
    runner = None
    in_flight = set()
    job_mode = "simulation"
    memory_handled = False
    deadline = time.monotonic() + settings.job_timeout_seconds

    def finish(status, *, answer=None, error_code=None):
        snapshot = JobResult(status, tuple(messages), tuple(executions), answer, iterations,
                             attempts, accounted, tuple(usages), error_code, mode=job_mode)
        report = build_report(asdict(snapshot), in_flight=in_flight)
        if (status == "completed" and not memory_handled
                and ((operations and registry is None) or not isinstance(provider, (MockModel, OllamaModel)))):
            answer = FinalAnswer(render_report(report),
                                 completed=tuple(item["call_id"] for item in report["completed"]),
                                 planned=tuple(item["call_id"] for item in report["proposed"]),
                                 questions=tuple(report["advisory"]["questions"]))
            messages.append(Message("assistant", answer.text))
            snapshot = replace(snapshot, messages=tuple(messages), answer=answer)
        elif status == "completed":
            messages.append(Message("assistant", answer.text))
            snapshot = replace(snapshot, messages=tuple(messages))
        snapshot = replace(snapshot, report_json=json.dumps(report, allow_nan=False))
        if checkpoint is not None:
            checkpoint(snapshot, None)
        return snapshot

    def save(intent=None):
        if checkpoint is not None:
            checkpoint(JobResult("running", tuple(messages), tuple(executions), None, iterations,
                                 attempts, accounted, tuple(usages), mode=job_mode), intent)

    def check():
        if cancel is not None and cancel.is_set():
            raise CallStopped("cancelled")
        if time.monotonic() >= deadline:
            raise CallStopped("timeout")

    try:
        if operations is None:
            operations = registry.names() if registry is not None else ("inspect_repository",)
        if (not isinstance(message, str) or not message.strip() or len(message) > 4000
                or not isinstance(operations, tuple) or any(not isinstance(name, str) for name in operations)
                or len(set(operations)) != len(operations)):
            return finish("provider_error", error_code="invalid_request")
        if registry is None:
            if any(name not in CATALOGUE for name in operations):
                return finish("provider_error", error_code="invalid_request")
            tools = {name: CATALOGUE[name] for name in operations}
            definitions = tuple(ToolDefinition(tool.name, tool.purpose,
                                json.dumps(tool.definition(settings.repositories)["parameters"]))
                                for tool in tools.values())
            tool_context = None
        else:
            from personal_dev_agent.tools.registry import LocalToolConnector, ToolContext
            if any(registry.get(name) is None for name in operations):
                return finish("provider_error", error_code="invalid_request")
            tools = {name: registry.get(name) for name in operations}
            definitions = registry.definitions(operations)
            tool_context = ToolContext(workspace=settings.workspace, state_path=settings.state_path)
        if memory_store is not None:
            from personal_dev_agent.memory.commands import handle_memory_command
            from personal_dev_agent.memory.context import build_context_messages
            cmd = handle_memory_command(
                message,
                memory_store,
                user_title=settings.jarvis_user_title,
                assistant_name=settings.jarvis_assistant_name,
            )
            if cmd.handled:
                messages.append(Message("user", message))
                memory_handled = True
                return finish("completed", answer=FinalAnswer(cmd.reply))
            system_prompt = instructions_for_settings(settings, capabilities=operations)
            context_budget = max(512, settings.max_job_tokens - settings.max_output_tokens - 512)
            messages.extend(build_context_messages(
                message,
                system_prompt=system_prompt,
                memory_store=memory_store,
                recent_messages=recent_messages,
                max_context_tokens=context_budget,
            ))
        else:
            system_prompt = (instructions_for_settings(settings, capabilities=operations)
                             if settings.model_provider == "ollama" else INSTRUCTIONS)
            messages.extend((Message("system", system_prompt), Message("user", message)))
        save()
        seen_ids = set()
        if provider is None:
            provider = (OllamaModel.from_settings(settings, fallback_to_mock=True)
                        if settings.model_provider == "ollama" else MockModel())
        if connector is None:
            if registry is None:
                connector = FakeConnector()
            else:
                connector = LocalToolConnector(
                    workspace=str(settings.workspace),
                    state_path=None if settings.state_path is None else str(settings.state_path),
                )

        while iterations < settings.max_tool_iterations:
            check()
            input_size = _request_size(messages, definitions)
            remaining = settings.max_job_tokens - accounted
            output_limit = min(settings.max_output_tokens, remaining - input_size)
            if output_limit < 1:
                return finish("token_limit")
            request = ModelRequest(
                tuple(messages), definitions, max_output_tokens=output_limit,
                timeout_seconds=max(1, min(settings.tool_timeout_seconds,
                                           math.ceil(deadline - time.monotonic()))),
            )
            iterations += 1
            save()
            if runner is None:
                runner = OfflineRunner(provider, connector, deadline, cancel)
            response = runner.invoke("model", request, request.timeout_seconds)
            if not isinstance(response, ModelResponse) or response.mode not in {"simulation", "local"}:
                return finish("invalid_response", error_code="invalid_response")
            if response.mode == "local":
                job_mode = "local"
            usages.append(response.usage)
            if response.usage.source == "unknown":
                return finish("invalid_response", error_code="invalid_response")
            if response.mode == "local" and response.usage.source == "local" and response.usage.output_tokens > 0:
                output_size = response.usage.output_tokens
                input_tokens = response.usage.input_tokens if response.usage.input_tokens > 0 else input_size
                accounted += input_tokens + output_size
            else:
                output_size = max(_response_size(response), response.usage.output_tokens)
                accounted += max(input_size, response.usage.input_tokens) + output_size
            save()
            check()
            if output_size > output_limit or accounted > settings.max_job_tokens:
                return finish("token_limit")
            if response.status == "incomplete":
                return finish("incomplete", error_code="incomplete")
            if response.status == "completed":
                successful = {event.call.call_id for event in executions if event.executed and event.result["ok"]}
                if (len(set(response.answer.completed)) != len(response.answer.completed)
                        or any(call_id not in successful for call_id in response.answer.completed)):
                    return finish("invalid_response", error_code="invalid_response")
                return finish("completed", answer=response.answer)
            if response.status != "tool_calls" or any(call.call_id in seen_ids for call in response.tool_calls):
                return finish("invalid_response", error_code="invalid_response")
            messages.append(Message("assistant", tool_calls=response.tool_calls))
            if attempts + len(response.tool_calls) > settings.max_tool_calls:
                return finish("tool_limit")
            # Never dispatch calls from the final permitted model iteration: no
            # remaining model turn would be available to consume their results.
            if iterations >= settings.max_tool_iterations:
                return finish("iteration_limit")
            seen_ids.update(call.call_id for call in response.tool_calls)
            save()
            for call in response.tool_calls:
                check()
                attempts += 1
                tool = tools.get(call.name)
                error = None
                if tool is None:
                    error = "tool_not_enabled"
                else:
                    try:
                        if registry is None:
                            tool.validate(call.arguments, settings.repositories)
                        else:
                            registry.validate_call(call.name, call.arguments, tool_context)
                    except ValueError:
                        error = "invalid_arguments"
                requires_approval = (tool.requires_approval if registry is not None else tool.risk != "read") if tool is not None else False
                if error is None and requires_approval:
                    prefix = "LOCAL" if registry is not None else "SIMULATION"
                    result = {"ok": False, "evidence": f"{prefix}: action requires owner approval",
                              "error": "approval_required"}
                    executions.append(ToolExecution(call, json.dumps(result), False))
                    messages.append(Message("tool", json.dumps(result), call_id=call.call_id))
                    return finish("approval_required")
                executed = False
                if error is None:
                    # Commit the dispatch intent before sending anything to the child.
                    save(intent=call)
                    in_flight.add(call.call_id)
                    executed = True
                    try:
                        raw = runner.invoke("tool", (call.name, call.arguments),
                                            min(tool.timeout, settings.tool_timeout_seconds))
                    except CallFailed as failure:
                        if failure.code == "timeout":
                            raise CallStopped("timeout") from None
                        raw = None
                    try:
                        raw = validate_result(raw, call, allow_local=(registry is not None))
                    except ContractError:
                        error = "invalid_tool_result"
                    else:
                        result = raw
                        if not raw["ok"]:
                            error = "tool_failed"
                if error is not None:
                    prefix = "LOCAL" if registry is not None else "SIMULATION"
                    result = ({**raw, "error": error} if error == "tool_failed" else
                              {"ok": False, "evidence": f"{prefix}: tool request failed", "error": error})
                check()
                encoded = json.dumps(result)
                executions.append(ToolExecution(call, encoded, executed))
                in_flight.discard(call.call_id)
                messages.append(Message("tool", encoded, call_id=call.call_id))
                save()
                failures = failures + 1 if not result["ok"] else 0
                if failures >= settings.max_consecutive_tool_failures:
                    return finish("tool_failures")
        return finish("iteration_limit")
    except CallStopped as stopped:
        return finish(stopped.reason)
    except CallFailed as failed:
        if failed.code == "timeout":
            return finish("timeout", error_code="timeout")
        return finish("provider_error", error_code=failed.code)
    except ContractError:
        return finish("invalid_response", error_code="invalid_response")
    finally:
        if runner is not None:
            runner.close()


def reply(message: str, settings: Settings | None = None) -> str:
    settings = load_settings() if settings is None else settings
    # The browser/CLI still offers no tools. run_job is the internal offline API.
    result = run_job(message, settings=settings, operations=())
    if result.status != "completed":
        code = "timeout" if result.status == "timeout" else result.error_code or "incomplete"
        raise ProviderError(code)
    return result.answer.text
