"""Durable local jobs; repeated request IDs never dispatch another run."""
from dataclasses import asdict, replace
import time

from personal_dev_agent.adapters.models.contract import ProviderError
from personal_dev_agent.agent.loop import run_job
from personal_dev_agent.config import ConfigurationError, Settings
from personal_dev_agent.state.store import StateStore
from personal_dev_agent.state import StateConflict
from personal_dev_agent.agent.runner import OfflineRunner, CallFailed, CallStopped
from personal_dev_agent.agent.tools import CATALOGUE, FakeConnector
from personal_dev_agent.agent.evidence import validate_result
from personal_dev_agent.adapters.models.contract import ContractError


class AgentService:
    def __init__(self, settings: Settings, store: StateStore | None = None):
        self.settings = settings
        self.store = StateStore(settings.state_path) if store is None else store
        self.store.recover_interrupted()
        self.store.purge_expired(days=settings.history_retention_days)

    def _default_adapter_name(self):
        return "OllamaModel" if self.settings.model_provider == "ollama" else "MockModel"

    def set_model_provider(self, provider: str) -> Settings:
        if provider not in {"mock", "ollama"}:
            raise ConfigurationError("MODEL_PROVIDER supports only mock or ollama")
        self.settings = replace(
            self.settings,
            model_provider=provider,
            model_name="offline-mock" if provider == "mock" else self.settings.jarvis_ollama_model,
        )
        return self.settings

    def _scope(self, operations, adapter, *, tool_registry=None):
        mode = "local" if (tool_registry == "local" or (self.settings.model_provider == "ollama" and adapter == "OllamaModel")) else "simulation"
        scope = {"repositories": sorted(self.settings.repositories), "operations": list(operations),
                 "model_provider": self.settings.model_provider, "model_name": self.settings.model_name,
                 "adapter": adapter, "mode": mode,
                 "limits": {name: getattr(self.settings, name) for name in (
                     "max_tool_iterations", "max_tool_calls", "max_consecutive_tool_failures", "max_job_tokens",
                     "max_output_tokens", "tool_timeout_seconds", "job_timeout_seconds")}}
        if tool_registry == "local":
            scope["tool_registry"] = "local"
            scope["workspace"] = str(self.settings.workspace)
        return scope

    def _approval_scope(self, approval_id):
        review = self.store.review_approval(approval_id)
        original = review["plan"]["scope"]
        current = self._scope(original["operations"], original["adapter"], tool_registry=original.get("tool_registry"))
        if original != current:
            self.store.invalidate_approval(approval_id)
            from personal_dev_agent.state import StateConflict
            raise StateConflict("Configuration changed; submit a new proposal for review")
        return current

    def decide_approval(self, approval_id, *, decision, digest, version):
        return self.store.decide_approval(approval_id, decision=decision, digest=digest, version=version,
                                         scope=self._approval_scope(approval_id))

    def resume_approved(self, approval_id, *, cancel=None):
        """Execute one stored approved step using only the built-in simulator.

        No injected connector, action arguments or model continuation is accepted.
        Claim is the authorization linearization point; a subsequent revocation
        cannot undo a claimed action. Failed/uncertain claims are never replayed.
        """
        from personal_dev_agent.state import StateConflict
        if cancel is not None and cancel.is_set():
            raise StateConflict("Dispatch was cancelled before claim")
        scope = self._approval_scope(approval_id)
        is_local = scope.get("tool_registry") == "local"
        remaining = self.store.review_approval(approval_id)["plan"].get("remaining_execution_seconds", 0)
        if type(remaining) not in (int, float) or not 0 < remaining <= self.settings.job_timeout_seconds:
            raise StateConflict("Execution time budget is unavailable; submit a new proposal")
        runner = None
        try:
            if is_local:
                from personal_dev_agent.tools import LocalToolConnector, build_default_registry
                local_connector = LocalToolConnector(
                    workspace=str(self.settings.workspace),
                    state_path=None if self.settings.state_path is None else str(self.settings.state_path),
                    approved=True,
                )
                local_registry = build_default_registry()
                runner = OfflineRunner(None, local_connector, time.monotonic() + remaining, cancel)
            else:
                local_registry = None
                runner = OfflineRunner(None, FakeConnector(), time.monotonic() + remaining, cancel)
            runner.check()
            job_id, run_id, call, _ = self.store.claim_approved_step(approval_id, scope=scope)
            timeout_limit = (local_registry.get(call.name).timeout if is_local else CATALOGUE[call.name].timeout)
            try:
                result = runner.invoke("tool", (call.name, call.arguments),
                                       min(self.settings.tool_timeout_seconds, timeout_limit))
                try:
                    result = validate_result(result, call, allow_local=is_local)
                except ContractError:
                    result = {"ok": False, "error": "invalid_tool_result"}
                    status = "invalid_response"
                else:
                    status = "completed" if result["ok"] else "tool_failures"
                    if not result["ok"]:
                        result = {**result, "error": "tool_failed"}
            except (CallStopped, CallFailed) as error:
                result = {"ok": False, "error": error.reason if isinstance(error, CallStopped) else error.code}
                status = "interrupted"
            self.store.finish_approved_step(approval_id, run_id, call, result, status=status)
        except (CallStopped, CallFailed):
            raise StateConflict("Simulation runner stopped before dispatch; review saved state") from None
        finally:
            if runner is not None:
                runner.close()
        return self.store.get_job(job_id)

    def submit(self, message, *, conversation_id=None, request_id=None, provider=None,
               connector=None, operations=(), cancel=None, registry=None):
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise ProviderError("invalid_request")
        self.store.recover_interrupted()
        self.store.purge_expired(days=self.settings.history_retention_days)
        if registry is not None and not operations:
            operations = registry.names()
        tool_registry = "local" if registry is not None else None
        scope = self._scope(operations, self._default_adapter_name() if provider is None else type(provider).__name__,
                            tool_registry=tool_registry)
        job, created = self.store.create_job(message, scope=scope, conversation_id=conversation_id, request_id=request_id)
        if not created:
            return self.store.get_job(job["id"])
        return self._execute(job, message, provider=provider, connector=connector, operations=operations,
                             cancel=cancel, registry=registry)

    def queue_browser_job(self, message, *, conversation_id=None, request_id=None):
        """Persist an offline-only browser submission before returning its identity."""
        self.store.recover_interrupted()
        self.store.purge_expired(days=self.settings.history_retention_days)
        return self.store.create_job(message, scope=self._scope((), self._default_adapter_name()),
                                     conversation_id=conversation_id, request_id=request_id)

    def run_browser_job(self, job_id, message, *, cancel):
        job = self.store.get_job(job_id)
        if job["status"] != "queued":
            return job
        if job["scope"] != self._scope((), self._default_adapter_name()):
            raise StateConflict("Browser job scope changed")
        return self._execute(job, message, cancel=cancel)

    def _execute(self, job, message, *, provider=None, connector=None, operations=(), cancel=None, registry=None):
        run_id = self.store.claim(job["id"], lease_seconds=self.settings.job_timeout_seconds + 30)

        def checkpoint(snapshot, intent):
            self.store.checkpoint(job["id"], run_id, asdict(snapshot),
                                  intent=None if intent is None else asdict(intent))
        try:
            run_job(message, settings=self.settings, provider=provider, connector=connector,
                    operations=operations, cancel=cancel, checkpoint=checkpoint, registry=registry)
        except BaseException:
            # Best effort only: an unavailable disk may leave the last committed
            # intent for lease-based recovery. Never retry a tool here.
            try:
                self.store.interrupt(job["id"], run_id)
            except Exception:
                pass
            raise
        return self.store.get_job(job["id"])
