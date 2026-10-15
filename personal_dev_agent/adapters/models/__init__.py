from typing import Protocol


class ModelAdapter(Protocol):
    def respond(self, message: str) -> str: ...
