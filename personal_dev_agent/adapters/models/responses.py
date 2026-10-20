"""Offline protocol demo and disabled live-provider placeholder."""
import json
import re

from personal_dev_agent.adapters.models.contract import (
    FinalAnswer, ModelRequest, ModelResponse, ProviderError, TokenUsage, ToolCall, json_object,
)
from personal_dev_agent.config import load_settings


class ResponsesModel:
    """Reserved for T20's real transport; never opens a connection in this release."""

    def __init__(self):
        load_settings()
        raise ProviderError("disabled")

    def respond(self, request: ModelRequest) -> ModelResponse:
        raise ProviderError("disabled")


class FakeResponsesModel:
    """Deterministic simulation of tool proposals/results through the shared contract."""

    def respond(self, request: ModelRequest) -> ModelResponse:
        if not isinstance(request, ModelRequest):
            raise ProviderError("invalid_request")
        if request.messages[-1].role == "tool":
            # Only report the latest batch, not successful results from earlier turns.
            results = []
            for message in reversed(request.messages):
                if message.role != "tool":
                    break
                results.append(message)
            completed, questions = [], []
            for message in reversed(results):
                result = json_object(message.content)
                if (result.get("ok") is True and isinstance(result.get("evidence"), str)
                        and result["evidence"].startswith("SIMULATION:")):
                    completed.append(message.call_id)
                else:
                    questions.append("Simulated tool did not provide successful simulation evidence.")
            return self.final(completed=tuple(completed), questions=tuple(questions))

        prompt = request.messages[-1].content
        tools = {tool.name: tool for tool in request.tools}
        write = any(word in prompt.lower() for word in ("draft", "pull request", "create pr"))
        name = "create_draft_pr" if write else "inspect_repository"
        if name not in tools:
            return self.final(questions=("This operation is not enabled for this job.",))
        properties = tools[name].parameters.get("properties", {})
        if not isinstance(properties, dict) or not isinstance(properties.get("repository", {}), dict):
            raise ProviderError("invalid_request")
        repository_schema = properties.get("repository", {})
        repositories = repository_schema.get("enum", [])
        if not isinstance(repositories, list) or any(not isinstance(repo, str) for repo in repositories):
            raise ProviderError("invalid_request")
        matches = [repo for repo in repositories if re.search(
            r"(?<![\w/.-])" + re.escape(repo) + r"(?![\w/-]|\.[\w.-])", prompt, re.IGNORECASE)]
        if len(matches) != 1:
            return self.final(questions=("Which exact allowed repository should I use? "
                                         + ", ".join(repositories),))
        arguments = {"repository": matches[0]}
        if write:
            arguments.update(branch="agent/demo", title="Offline demo draft")
        used = {call.call_id for message in request.messages for call in message.tool_calls}
        number = 1
        while f"demo_call_{number}" in used:
            number += 1
        return ModelResponse(
            status="tool_calls", mode="simulation", usage=TokenUsage(0, 0, "simulated"),
            tool_calls=(ToolCall(f"demo_call_{number}", name, json.dumps(arguments)),),
        )

    @staticmethod
    def final(*, completed=(), questions=()) -> ModelResponse:
        report = {"completed": list(completed), "planned": [], "questions": list(questions)}
        return ModelResponse(
            status="completed", mode="simulation", usage=TokenUsage(0, 0, "simulated"),
            answer=FinalAnswer("SIMULATION: " + json.dumps(report),
                               completed=completed, questions=questions),
        )
