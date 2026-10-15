import os

from personal_dev_agent.adapters.models.mock import MockModel


def reply(message: str) -> str:
    provider = os.getenv("MODEL_PROVIDER", "mock")
    if provider != "mock":
        raise ValueError("Only the offline mock provider is enabled; no API calls were made")
    return MockModel().respond(message)
