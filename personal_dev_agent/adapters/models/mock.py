from personal_dev_agent.adapters.models.contract import (
    FinalAnswer, ModelRequest, ModelResponse, ProviderError, TokenUsage,
)


class MockModel:
    def respond(self, request: ModelRequest) -> ModelResponse:
        if not isinstance(request, ModelRequest):
            raise ProviderError("invalid_request")
        message = next((item.content for item in reversed(request.messages) if item.role == "user"), None)
        if message is None:
            raise ProviderError("invalid_request")
        return ModelResponse(
            status="completed", answer=FinalAnswer(f"[offline mock] Received: {message}"),
            usage=TokenUsage(0, 0, "simulated"), mode="simulation",
        )
