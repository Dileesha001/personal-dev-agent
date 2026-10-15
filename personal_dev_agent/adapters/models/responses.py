"""Small Responses HTTP adapter; network access must be explicitly enabled."""
import json
import os
from urllib.request import Request, urlopen


class ResponsesModel:
    def __init__(self):
        if os.getenv("OPENAI_ALLOW_PAID") != "1":
            raise ValueError("Live API disabled: OPENAI_ALLOW_PAID=1 is required")
        self.key = os.environ["OPENAI_API_KEY"]
        self.model = os.environ["OPENAI_MODEL"]
        if not self.key.strip() or not self.model.strip():
            raise ValueError("API key and model are required")

    def respond(self, request):
        body = dict(request, model=self.model, store=False, truncation="disabled")
        req = Request("https://api.openai.com/v1/responses", json.dumps(body).encode(),
                      {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        # No automatic retries: a failed request may already have incurred usage.
        with urlopen(req, timeout=20) as response:
            data = response.read(1_048_577)
        if len(data) > 1_048_576:
            raise ValueError("API response exceeded limit")
        return json.loads(data)


class FakeResponsesModel:
    """Offline protocol demo, not a real model quality evaluation."""
    def respond(self, request):
        inputs = request["input"]
        results = [i for i in inputs if i.get("type") == "function_call_output"]
        if results:
            completed = [i["call_id"] for i in results if json.loads(i["output"]).get("ok")]
            return self.final(completed=completed)
        prompt = inputs[0]["content"]
        repositories = request["tools"][0]["parameters"]["properties"]["repository"]["enum"] if request["tools"] else []
        matches = [r for r in repositories if r in prompt]
        if len(matches) != 1:
            return self.final(questions=["Which exact allowed repository should I use? " + ", ".join(repositories)])
        write = any(word in prompt.lower() for word in ("draft", "pull request", "create pr"))
        name = "create_draft_pr" if write else "inspect_repository"
        if name not in {t["name"] for t in request["tools"]}:
            return self.final(questions=["This operation is not enabled for this job."])
        args = {"repository": matches[0]}
        if write:
            args.update(branch="agent/demo", title="Offline demo draft")
        return {"status": "completed", "usage": {"input_tokens": 1, "output_tokens": 1},
                "output": [{"type": "function_call", "call_id": "demo_call", "name": name, "arguments": json.dumps(args)}]}

    @staticmethod
    def final(completed=None, questions=None):
        return {"status": "completed", "usage": {"input_tokens": 1, "output_tokens": 1},
                "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(
                    {"completed": completed or [], "planned": [], "questions": questions or []})}]}]}
