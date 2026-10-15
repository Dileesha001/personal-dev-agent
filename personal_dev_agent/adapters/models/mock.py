class MockModel:
    def respond(self, message: str) -> str:
        return f"[offline mock] Received: {message}"
