"""Queue references to durably saved jobs; delivery never authorizes replay."""
import json

from personal_dev_agent.state import StateConflict, StateError


class CloudBrowserJobs:
    def __init__(self, service, queue, queue_url):
        self.service, self.queue, self.queue_url = service, queue, queue_url

    def submit(self, message, *, conversation_id=None, request_id):
        admission = getattr(self.service, "admission", None)
        if admission is not None and admission() is not True:
            raise StateConflict("Hosted execution is disabled")
        job, _ = self.service.queue_browser_job(message,
            conversation_id=conversation_id, request_id=request_id)
        saved = self.service.store.get_job(job["id"])
        if saved["status"] == "queued":
            if admission is not None and admission() is not True:
                self.service.store.interrupt_queued(job["id"])
                return self.service.store.get_job(job["id"])
            # A lost send response can produce duplicate messages. claim() is
            # the durable one-time execution boundary, not SQS delivery.
            self.queue.send_message(QueueUrl=self.queue_url,
                MessageBody=json.dumps({"job_id": job["id"]}))
        return saved

    def cancel(self, job_id):
        self.service.store.request_cancel(job_id)
        return self.service.store.get_job(job_id)

    def close(self):
        pass


def consume_job(service, body):
    if not isinstance(body, str) or len(body) > 256:
        raise StateError("Invalid job reference")
    reference = json.loads(body)
    if not isinstance(reference, dict) or set(reference) != {"job_id"}:
        raise StateError("Invalid job reference")
    job = service.store.get_job(reference["job_id"])
    if job["status"] != "queued":
        return job
    message = job["snapshot"]["messages"][0]["content"]

    class Cancellation:
        def is_set(self):
            admission = getattr(service, "admission", None)
            if admission is not None and admission() is not True:
                return True
            current = service.store.get_job(job["id"])
            return (current["status"] not in {"queued", "running"}
                    or current["snapshot"].get("cancellation_requested", False))

    try:
        return service.run_browser_job(job["id"], message, cancel=Cancellation())
    except StateConflict:
        # A competing consumer may already own the run. Never execute again.
        return service.store.get_job(job["id"])
