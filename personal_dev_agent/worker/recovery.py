"""Durable development dispatch. Interrupted/uncertain work is never replayed."""
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import os
import re
import time
import uuid

from .development import DevelopmentService, DevelopmentResult, DevelopmentError, FileEdit, content_digest
from .docker import DockerWorker, LABEL, _payload
from .journal import DevelopmentJournal, JournalError, JournalConflict, _json


STORE_LABEL = "personal-dev-agent.store"
RUN_LABEL = "personal-dev-agent.run"
OWNERSHIP_LABEL = "personal-dev-agent.ownership"


class CombinedCancellation:
    def __init__(self, journal, job_id, generation, external=None):
        self.journal, self.job_id, self.generation, self.external = journal, job_id, generation, external
        self._next_poll, self._cancelled = 0, False

    def is_set(self):
        if self.external is not None and self.external.is_set() and not self._cancelled:
            self.journal.cancel(self.job_id)
            self._cancelled = True
        if not self._cancelled and time.monotonic() >= self._next_poll:
            self._cancelled = self.journal.cancelled(self.job_id, self.generation)
            self._next_poll = time.monotonic() + 0.05
        return self._cancelled


class RunObserver:
    def __init__(self, journal, job_id, generation):
        self.journal, self.job_id, self.generation = journal, job_id, generation

    def checkpoint(self, report):
        self.journal.checkpoint(self.job_id, self.generation, report)

    def command_started(self, command):
        self.journal.command(self.job_id, self.generation, command)

    def command_finished(self, command, exit_code):
        self.journal.command(self.job_id, self.generation, command, exit_code)

    def phase_started(self, phase, digest):
        self.journal.phase(self.job_id, self.generation, phase, digest)

    def output(self, stdout, stderr):
        self.journal.output(self.job_id, self.generation, stdout, stderr)

    @contextmanager
    def checkout(self):
        path = self.journal.checkout_path(self.job_id)
        ownership = self.journal.resource(self.job_id, self.generation, "checkout", self.job_id, {})
        created = False
        try:
            self.journal._safe_path(path)
            path.mkdir(mode=0o700)
            created = True
            with (path / ".pda-owner").open("x", encoding="ascii") as marker:
                marker.write(ownership)
                marker.flush()
                os.fsync(marker.fileno())
            yield path
        finally:
            if created:
                self.journal.cleanup_checkout(self.job_id, ownership)
                self.journal.resource_done(self.job_id, "checkout", self.job_id)

    def container_intent(self, name, image_id, context, *, runtime_id, endpoint):
        if self.journal.cancelled(self.job_id, self.generation):
            raise JournalConflict("cancelled_before_dispatch")
        ownership = self.journal.resource(self.job_id, self.generation, "container", name,
                                           {"image_id": image_id, "context": context, "runtime_id": runtime_id, "endpoint": endpoint})
        return {STORE_LABEL: self.journal.store_id, RUN_LABEL: self.job_id, OWNERSHIP_LABEL: ownership}

    def container_cleaned(self, name):
        self.journal.resource_done(self.job_id, "container", name)


class DurableDevelopmentService:
    def __init__(self, settings, worker=None, *, journal=None, owner_id="local-owner"):
        self.settings, self.worker = settings, worker
        self.journal = DevelopmentJournal(settings, owner_id=owner_id) if journal is None else journal

    def get(self, job_id):
        return DevelopmentResult(_json(self.journal.get(job_id)))

    def cancel(self, job_id):
        return DevelopmentResult(_json(self.journal.cancel(job_id)))

    def recover(self):
        return self.journal.recover(cleanup_container=self._cleanup_container)

    def _cleanup_container(self, job_id, resource):
        name = resource["name"]
        if not re.fullmatch(r"pda-worker-[a-f0-9]{32}", name):
            raise JournalError("invalid_recovery_container")
        metadata = json.loads(resource["metadata_json"])
        worker = DockerWorker(metadata["image_id"], context=metadata["context"])
        endpoint = worker._json("context", "inspect", worker.context)[0]["Endpoints"]["docker"]["Host"]
        if not endpoint.replace("\\", "/").startswith(("npipe:////./pipe/", "unix:///")):
            raise JournalError("local_recovery_runtime_required")
        runtime_id = worker._json("info", "--format", "{{json .ID}}")
        if runtime_id != metadata["runtime_id"] or endpoint != metadata["endpoint"]:
            raise JournalError("recovery_runtime_identity_changed")
        present = worker._command("container", "ls", "--all", "--filter", "name=^/" + name + "$", "--format", "{{.ID}}")
        if not present.strip():
            return
        container = worker._json("container", "inspect", name)[0]
        expected = {LABEL: name, STORE_LABEL: self.journal.store_id, RUN_LABEL: job_id, OWNERSHIP_LABEL: resource["ownership"]}
        if (container.get("Image") != metadata["image_id"] or any(
                container.get("Config", {}).get("Labels", {}).get(key) != value for key, value in expected.items())):
            raise JournalError("recovery_container_ownership_mismatch")
        worker._command("container", "rm", "--force", name)

    def submit(self, *, request_id=None, cancel=None, **plan):
        if self.worker is None:
            raise JournalError("development_worker_required")
        try:
            if (set(plan) - {"repository", "base_sha", "read_paths", "write_paths", "edits", "regression_edits"}
                    or plan["repository"] not in self.settings.repositories
                    or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", plan["base_sha"])
                    or not isinstance(plan["read_paths"], tuple) or not 1 <= len(plan["read_paths"]) <= 90
                    or not isinstance(plan["write_paths"], frozenset) or not 1 <= len(plan["write_paths"]) <= 30):
                raise JournalError("invalid_development_plan")
            _payload({path: "" for path in (*plan["read_paths"], *plan["write_paths"])}, None, "stage")
            if any(not isinstance(plan.get(key, ()), tuple) or any(type(edit) is not FileEdit for edit in plan.get(key, ()))
                   for key in ("edits", "regression_edits")):
                raise JournalError("invalid_development_plan")
            edits = {key: [{"path": edit.path, "expected_sha256": edit.expected_sha256,
                           "content_digest": None if edit.content is None else content_digest(edit.content)}
                          for edit in plan.get(key, ())] for key in ("edits", "regression_edits")}
            policy = {"version": 1, "workspace": str(self.settings.workspace), "repositories": sorted(self.settings.repositories),
                      "repository": plan["repository"], "base_sha": plan["base_sha"], "read_paths": list(plan["read_paths"]),
                      "write_paths": sorted(plan["write_paths"]), **edits, "image_id": self.worker.image_id,
                      "context": self.worker.context, "limits": asdict(self.worker.limits),
                      "job_timeout_seconds": self.settings.job_timeout_seconds}
            fingerprint = hashlib.sha256(_json(policy).encode()).hexdigest()
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            if isinstance(error, JournalError):
                raise
            raise JournalError("invalid_development_plan") from None
        request_id = uuid.uuid4().hex if request_id is None else request_id
        initial = {"repository": policy["repository"], "base_sha": policy["base_sha"], "mode": "isolated_local",
                   "publication": "not_published", "changed_files": [], "diff": "", "commit_sha": None}
        try:
            record, created = self.journal.claim(request_id, fingerprint, initial)
        except JournalConflict as error:
            if str(error) != "development_concurrency_limit":
                raise
            self.recover()
            record, created = self.journal.claim(request_id, fingerprint, initial)
        job_id, generation = record["id"], record["generation"]
        if not created:
            if record["status"] in {"running", "recovering"}:
                self.recover()
            return self.get(job_id)
        with self.journal.run_lock(job_id) as acquired:
            if not acquired:
                raise JournalConflict("development_dispatch_lock_unavailable")
            observer = RunObserver(self.journal, job_id, generation)
            cancellation = CombinedCancellation(self.journal, job_id, generation, cancel)
            try:
                result = DevelopmentService(self.settings, self.worker, redactor=self.journal.redactor).run(
                    **plan, cancel=cancellation, job_id=job_id, observer=observer)
                report = result.report
                resources = self.journal.get(job_id)["resources"]
                report["cleanup_confirmed"] = all(item["state"] == "cleaned" for item in resources)
                if not report["cleanup_confirmed"]:
                    report.update(status="failed", reason="development_cleanup_unconfirmed")
                self.journal.checkpoint(job_id, generation, report, finished=True)
            except BaseException as error:
                try:
                    report = self.journal.get(job_id)
                    report.update(status="interrupted", reason="development_controller_stopped")
                    if report.get("in_flight"):
                        report["in_flight"]["state"] = "uncertain"
                    self.journal.checkpoint(job_id, generation, report, finished=True)
                except JournalError:
                    pass
                if str(error) in {"cancelled_before_dispatch", "cancelled", "cancelled_before_phase"}:
                    return self.get(job_id)
                raise
        return self.get(job_id)
