"""Explicit browser-test fixture: temporary state, fake tools and a slow offline model."""
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time

from tests.integration.browser_models import SlowMock
from personal_dev_agent.adapters.models.responses import FakeResponsesModel
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


class BrowserTestService(AgentService):
    def run_browser_job(self, job_id, message, *, cancel):
        job = self.store.get_job(job_id)
        if job['status'] != 'queued':
            return job
        return self._execute(job, message, provider=SlowMock(), cancel=cancel)


def main():
    with tempfile.TemporaryDirectory() as directory:
        settings = Settings(workspace=Path(directory), repositories=frozenset({'owner/sandbox'}))
        service = BrowserTestService(settings)
        service.submit('<img src=x onerror="window.injected=true"> inspect owner/sandbox',
                       provider=FakeResponsesModel(), operations=('inspect_repository',))
        proposal = service.submit('Create draft PR owner/sandbox', provider=FakeResponsesModel(),
                                  operations=('create_draft_pr',))
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            server.settings = settings
            server.auth = OwnerAuth('browser-integration-secret-' * 3)
            server.service = service
            stop_file = Path(directory) / 'stop'
            def stop_on_file():
                while not stop_file.exists():
                    time.sleep(.1)
                server.shutdown()
            threading.Thread(target=stop_on_file, daemon=True).start()
            print(json.dumps({'origin': f'http://127.0.0.1:{server.server_port}', 'stop_file': str(stop_file), 'approval_id': proposal['approvals'][0]['id']}), flush=True)
            try:
                server.serve_forever()
            finally:
                if hasattr(server, 'router'):
                    server.router.close()
                    deadline = time.monotonic() + 5
                    while server.router.browser_jobs._active and time.monotonic() < deadline:
                        time.sleep(.01)


if __name__ == '__main__':
    main()
