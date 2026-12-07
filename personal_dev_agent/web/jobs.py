"""Bounded offline browser jobs; HTTP disconnect never replays accepted work."""
from concurrent.futures import ThreadPoolExecutor
import threading

from personal_dev_agent.state import StateConflict, StateError


class JobCapacity(Exception):
    pass


class BrowserJobs:
    def __init__(self, service, slots=None):
        self.service = service
        count = service.settings.max_concurrent_jobs
        self.slots = threading.BoundedSemaphore(count) if slots is None else slots
        self._executor = ThreadPoolExecutor(max_workers=count, thread_name_prefix="browser-job")
        self._active = {}
        self._lock = threading.Lock()
        self._closed = False

    def submit(self, message, *, conversation_id=None, request_id):
        with self._lock:
            if self._closed:
                raise StateConflict("Browser controller is shutting down")
            existing = self.service.store.find_request(request_id)
            if existing is not None:
                # create_job validates the immutable payload fingerprint without dispatch.
                job, _ = self.service.queue_browser_job(message, conversation_id=conversation_id, request_id=request_id)
                return self.service.store.get_job(job["id"])
            if not self.slots.acquire(blocking=False):
                raise JobCapacity
            try:
                job, created = self.service.queue_browser_job(message, conversation_id=conversation_id, request_id=request_id)
                if not created:
                    record = self.service.store.get_job(job["id"])
                    self.slots.release()
                    return record
                cancel = threading.Event()
                self._active[job["id"]] = cancel
                try:
                    self._executor.submit(self._run, job["id"], message, cancel)
                except Exception:
                    self._active.pop(job["id"], None)
                    self.service.store.interrupt_queued(job["id"])
                    raise
            except Exception:
                self.slots.release()
                raise
        return self.service.store.get_job(job["id"])

    def _run(self, job_id, message, cancel):
        try:
            self.service.run_browser_job(job_id, message, cancel=cancel)
        except Exception:
            try:
                self.service.store.interrupt_queued(job_id)
            except StateError:
                pass
        finally:
            with self._lock:
                self.slots.release()
                self._active.pop(job_id, None)

    def cancel(self, job_id):
        with self._lock:
            job = self.service.store.get_job(job_id)
            event = self._active.get(job_id)
            if job["status"] == "running" and event is None:
                raise StateConflict("This running job is not controlled by the browser process")
            self.service.store.request_cancel(job_id)
            if event is not None:
                event.set()
        return self.service.store.get_job(job_id)

    def close(self):
        with self._lock:
            self._closed = True
            for job_id, event in self._active.items():
                event.set()
                try:
                    self.service.store.request_cancel(job_id)
                except StateError:
                    pass
        self._executor.shutdown(wait=False)
