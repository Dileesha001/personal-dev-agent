"""Disposable loopback UI fixture; simulated provider, no AWS or real funding."""
import copy
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.web.api import Router, result
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler
from personal_dev_agent.live.cloud_usage import CloudUsageLedger
from personal_dev_agent.live.hosted_jobs import HostedModelJobs
from tests import test_cloud_usage as fixtures


class Records(fixtures.AtomicMemoryRecords):
    def list_jobs(self, owner):
        with self.lock:
            return [{**copy.deepcopy(value), 'sk': key} for key, value in self.items.items()
                    if key.startswith('job#') and value.get('document', {}).get('owner') == owner], False


class Model:
    calls = 0

    def respond(self, request):
        from personal_dev_agent.adapters.models.contract import FinalAnswer, ModelResponse, TokenUsage
        self.calls += 1
        time.sleep(1)
        return ModelResponse('completed', TokenUsage(20, 8, 'reported'), 'live', FinalAnswer(
            'Simulated browser fixture answer. <img src=x onerror="window.injected=true">'))


def main():
    fixture = fixtures.CloudUsageTests()
    fixture.setUp()
    records = Records()
    ledger = CloudUsageLedger(records, clock=lambda: fixture.now)
    ledger.authorize(fixture.funding)
    model = Model()
    with tempfile.TemporaryDirectory() as directory:
        service = AgentService(Settings(workspace=Path(directory)))
        auth = OwnerAuth('browser-live-fixture-secret-' * 3)
        live = HostedModelJobs(ledger, owner=auth.owner_id, admitted=lambda: True, model=model)
        def send(reference):
            threading.Thread(target=live.run, args=(reference,), daemon=True).start()
        live.send = send
        class TestRouter(Router):
            def _route(self, request, body, cancel):
                if request.path == '/api/fixture-status':
                    return result(200, {'simulated_provider_calls': model.calls})
                return super()._route(request, body, cancel)
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            origin = 'http://127.0.0.1:' + str(server.server_port)
            server.auth, server.service, server.settings = auth, service, service.settings
            server.router = TestRouter(origin=origin, auth=auth, service=service, settings=service.settings,
                                       secure=False, live_jobs=live)
            stop = Path(directory) / 'stop'
            def shutdown():
                while not stop.exists():
                    time.sleep(.1)
                server.shutdown()
            threading.Thread(target=shutdown, daemon=True).start()
            print(json.dumps({'origin': origin, 'stop_file': str(stop)}), flush=True)
            try:
                server.serve_forever()
            finally:
                server.router.close()


if __name__ == '__main__':
    main()
