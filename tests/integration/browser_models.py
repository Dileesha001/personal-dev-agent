"""Importable test model for Windows multiprocessing spawn."""
import time

from personal_dev_agent.adapters.models.mock import MockModel


class SlowMock(MockModel):
    def respond(self, request):
        time.sleep(2)
        return super().respond(request)
