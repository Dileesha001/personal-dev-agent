"""Durable local jobs; repeated request IDs never dispatch another run."""
from dataclasses import asdict, replace
import re
import time

from personal_dev_agent.adapters.models.contract import ContractError, FinalAnswer, Message, ModelRequest, ProviderError
from personal_dev_agent.adapters.models.mock import MockModel
from personal_dev_agent.adapters.models.ollama import OllamaModel
from personal_dev_agent.agent.instructions import instructions_for_settings
from personal_dev_agent.agent.loop import JobResult, run_job
from personal_dev_agent.config import ConfigurationError, Settings
from personal_dev_agent.state.store import StateStore
from personal_dev_agent.state import StateConflict
from personal_dev_agent.agent.runner import OfflineRunner, CallFailed, CallStopped
from personal_dev_agent.agent.tools import CATALOGUE, FakeConnector
from personal_dev_agent.agent.evidence import validate_result
from personal_dev_agent.adapters.models.contract import ContractError


class AgentService:
    def __init__(self, settings: Settings, store: StateStore | None = None, memory_store=None):
        self.settings = settings
        self.store = StateStore(settings.state_path) if store is None else store
        self.memory_store = memory_store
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

    def _scope(self, operations, adapter, *, tool_registry=None, memory_enabled=False):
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
        if memory_enabled:
            scope["memory_enabled"] = True
        return scope

    def _approval_scope(self, approval_id):
        review = self.store.review_approval(approval_id)
        original = review["plan"]["scope"]
        current = self._scope(
            original["operations"],
            original["adapter"],
            tool_registry=original.get("tool_registry"),
            memory_enabled=bool(original.get("memory_enabled")),
        )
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

    def _recent_messages(self, conversation_id, *, exclude_job_id):
        if not conversation_id:
            return ()
        conv = self.store.history(conversation_id=conversation_id)
        recent = []
        for entry in conv.get("jobs", []):
            if entry.get("id") == exclude_job_id:
                continue
            for item in (entry.get("snapshot") or {}).get("messages", []):
                role = item.get("role")
                content = item.get("content", "")
                if role in {"user", "assistant"} and isinstance(content, str) and content.strip() and not item.get("tool_calls"):
                    recent.append(Message(role, content))
        return tuple(recent)

    def submit(self, message, *, conversation_id=None, request_id=None, provider=None,
               connector=None, operations=(), cancel=None, registry=None, memory_store=None):
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise ProviderError("invalid_request")
        self.store.recover_interrupted()
        self.store.purge_expired(days=self.settings.history_retention_days)
        if registry is not None and not operations:
            operations = registry.names()
        active_memory = self.memory_store if memory_store is None else memory_store
        tool_registry = "local" if registry is not None else None
        scope = self._scope(operations, self._default_adapter_name() if provider is None else type(provider).__name__,
                            tool_registry=tool_registry, memory_enabled=(active_memory is not None))
        job, created = self.store.create_job(message, scope=scope, conversation_id=conversation_id, request_id=request_id)
        if not created:
            return self.store.get_job(job["id"])
        recent = self._recent_messages(job["conversation_id"], exclude_job_id=job["id"]) if active_memory is not None else ()
        return self._execute(job, message, provider=provider, connector=connector, operations=operations,
                             cancel=cancel, registry=registry, memory_store=active_memory, recent_messages=recent)

    def queue_browser_job(self, message, *, conversation_id=None, request_id=None):
        """Persist an offline-only browser submission before returning its identity."""
        self.store.recover_interrupted()
        self.store.purge_expired(days=self.settings.history_retention_days)
        return self.store.create_job(
            message,
            scope=self._scope((), self._default_adapter_name(), memory_enabled=(self.memory_store is not None)),
            conversation_id=conversation_id,
            request_id=request_id,
        )

    def run_browser_job(self, job_id, message, *, cancel):
        job = self.store.get_job(job_id)
        if job["status"] != "queued":
            return job
        if job["scope"] != self._scope((), self._default_adapter_name(), memory_enabled=(self.memory_store is not None)):
            raise StateConflict("Browser job scope changed")
        if self.memory_store is not None:
            from personal_dev_agent.agent.local_commands import handle_local_command
            local_reply = handle_local_command(message, self.settings)
            if local_reply is not None:
                run_id = self.store.claim(job["id"], lease_seconds=self.settings.job_timeout_seconds + 30)
                snapshot = asdict(JobResult(
                    "completed",
                    (Message("user", message), Message("assistant", local_reply)),
                    answer=FinalAnswer(local_reply),
                    iterations=0,
                    mode="local" if self.settings.model_provider == "ollama" else "simulation",
                ))
                self.store.checkpoint(job["id"], run_id, snapshot)
                return self.store.get_job(job["id"])
        recent = (
            self._recent_messages(job["conversation_id"], exclude_job_id=job["id"])
            if self.memory_store is not None else ()
        )
        return self._execute(
            job,
            message,
            cancel=cancel,
            memory_store=self.memory_store,
            recent_messages=recent,
        )

    def _execute(self, job, message, *, provider=None, connector=None, operations=(), cancel=None,
                 registry=None, memory_store=None, recent_messages=()):
        run_id = self.store.claim(job["id"], lease_seconds=self.settings.job_timeout_seconds + 30)

        def checkpoint(snapshot, intent):
            self.store.checkpoint(job["id"], run_id, asdict(snapshot),
                                  intent=None if intent is None else asdict(intent))
        try:
            run_job(message, settings=self.settings, provider=provider, connector=connector,
                    operations=operations, cancel=cancel, checkpoint=checkpoint, registry=registry,
                    memory_store=memory_store, recent_messages=recent_messages)
        except BaseException:
            # Best effort only: an unavailable disk may leave the last committed
            # intent for lease-based recovery. Never retry a tool here.
            try:
                self.store.interrupt(job["id"], run_id)
            except Exception:
                pass
            raise
        return self.store.get_job(job["id"])

    def stream_chat(self, message, *, conversation_id=None, request_id=None, cancel=None, memory_store=None):
        """Stream a local/offline chat reply via SSE events and persist the saved job."""
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise ProviderError("invalid_request")
        cleaned_message = message.strip()
        self.store.recover_interrupted()
        self.store.purge_expired(days=self.settings.history_retention_days)
        active_memory = self.memory_store if memory_store is None else memory_store
        scope = self._scope(
            (),
            self._default_adapter_name(),
            memory_enabled=(active_memory is not None),
        )
        job, created = self.store.create_job(
            cleaned_message,
            scope=scope,
            conversation_id=conversation_id,
            request_id=request_id,
        )
        mode = "local" if self.settings.model_provider == "ollama" else "offline"
        if not created:
            existing = self.store.get_job(job["id"])
            answer_text = ((existing.get("snapshot") or {}).get("answer") or {}).get("text", "")
            yield ("start", {
                "job_id": existing["id"],
                "conversation_id": existing["conversation_id"],
                "mode": existing["snapshot"].get("mode", mode),
                "model_name": self.settings.model_name,
                "replayed": True,
            })
            if answer_text:
                yield ("token", {"delta": answer_text})
            yield ("done", {
                "job_id": existing["id"],
                "conversation_id": existing["conversation_id"],
                "status": existing["status"],
                "mode": existing["snapshot"].get("mode", mode),
                "reply": answer_text,
                "report": existing["report"],
            })
            return

        run_id = self.store.claim(job["id"], lease_seconds=self.settings.job_timeout_seconds + 30)
        yield ("start", {
            "job_id": job["id"],
            "conversation_id": job["conversation_id"],
            "mode": mode,
            "model_name": self.settings.model_name,
        })
        recent = self._recent_messages(job["conversation_id"], exclude_job_id=job["id"])[-10:]
        system_prompt = instructions_for_settings(self.settings)
        prompt_messages = (Message("system", system_prompt), *recent, Message("user", cleaned_message))
        if active_memory is not None:
            from personal_dev_agent.memory.commands import handle_memory_command
            cmd = handle_memory_command(
                cleaned_message,
                active_memory,
                user_title=self.settings.jarvis_user_title,
                assistant_name=self.settings.jarvis_assistant_name,
            )
            direct_reply = cmd.reply if cmd.handled else None
            direct_mode = "local" if cmd.handled and mode == "local" else "simulation"
            if direct_reply is None:
                from personal_dev_agent.agent.local_commands import handle_local_command
                direct_reply = handle_local_command(cleaned_message, self.settings)
                if direct_reply is not None:
                    direct_mode = "local"
            if direct_reply is not None:
                snapshot = asdict(JobResult(
                    "completed",
                    (Message("user", cleaned_message), Message("assistant", direct_reply)),
                    answer=FinalAnswer(direct_reply),
                    iterations=0,
                    mode=direct_mode,
                ))
                self.store.checkpoint(job["id"], run_id, snapshot)
                record = self.store.get_job(job["id"])
                for part in re.findall(r"\S+\s*", direct_reply) or [direct_reply]:
                    yield ("token", {"delta": part})
                yield ("done", {
                    "job_id": record["id"],
                    "conversation_id": record["conversation_id"],
                    "status": record["status"],
                    "mode": "local" if direct_mode == "local" else "offline",
                    "reply": record["snapshot"]["answer"]["text"],
                    "report": record["report"],
                })
                return
            from personal_dev_agent.memory.context import build_context_messages
            prompt_messages = build_context_messages(
                cleaned_message,
                system_prompt=system_prompt,
                recent_messages=recent,
                memory_store=active_memory,
                max_context_tokens=max(512, self.settings.max_job_tokens - self.settings.max_output_tokens),
            )

        request = ModelRequest(
            prompt_messages,
            max_output_tokens=self.settings.max_output_tokens,
            timeout_seconds=max(self.settings.tool_timeout_seconds, 90),
        )
        chunks: list[str] = []
        usage_tuple = ()
        actual_mode = "local" if mode == "local" else "simulation"
        try:
            if self.settings.model_provider == "ollama":
                adapter = OllamaModel.from_settings(self.settings, fallback_to_mock=True)
                for chunk in adapter.stream(request):
                    if cancel is not None and cancel.is_set():
                        break
                    if chunk.delta:
                        chunks.append(chunk.delta)
                        yield ("token", {"delta": chunk.delta})
                    if chunk.done and chunk.response is not None:
                        actual_mode = chunk.response.mode
                        usage_tuple = (chunk.response.usage,)
                        if not chunks and chunk.response.answer is not None and chunk.response.answer.text:
                            chunks.append(chunk.response.answer.text)
                            yield ("token", {"delta": chunk.response.answer.text})
            else:
                response = MockModel().respond(request)
                actual_mode = response.mode
                usage_tuple = (response.usage,)
                text = response.answer.text if response.answer is not None else ""
                for part in re.findall(r"\S+\s*", text) or ([text] if text else []):
                    if cancel is not None and cancel.is_set():
                        break
                    chunks.append(part)
                    yield ("token", {"delta": part})

            if cancel is not None and cancel.is_set():
                cancelled_snap = asdict(JobResult(
                    "cancelled",
                    (Message("user", cleaned_message),),
                    error_code="cancelled",
                    mode=actual_mode,
                ))
                cancelled_snap["cancellation_requested"] = True
                self.store.checkpoint(job["id"], run_id, cancelled_snap)
                record = self.store.get_job(job["id"])
                yield ("done", {
                    "job_id": record["id"],
                    "conversation_id": record["conversation_id"],
                    "status": record["status"],
                    "mode": "local" if actual_mode == "local" else "offline",
                    "reply": "",
                    "report": record["report"],
                })
                return

            full_text = "".join(chunks)
            accounted = sum(u.input_tokens + u.output_tokens for u in usage_tuple)
            done_snap = asdict(JobResult(
                "completed",
                (Message("user", cleaned_message), Message("assistant", full_text)),
                answer=FinalAnswer(full_text),
                iterations=1,
                accounted_tokens=accounted,
                usage=usage_tuple,
                mode=actual_mode,
            ))
            self.store.checkpoint(job["id"], run_id, done_snap)
            record = self.store.get_job(job["id"])
            yield ("done", {
                "job_id": record["id"],
                "conversation_id": record["conversation_id"],
                "status": record["status"],
                "mode": "local" if actual_mode == "local" else "offline",
                "reply": record["snapshot"]["answer"]["text"],
                "report": record["report"],
            })
        except ProviderError as err:
            err_snap = asdict(JobResult(
                "provider_error",
                (Message("user", cleaned_message),),
                error_code=err.code,
                mode="local" if mode == "local" else "simulation",
            ))
            try:
                self.store.checkpoint(job["id"], run_id, err_snap)
            except Exception:
                pass
            if err.code == "timeout":
                friendly = "Local Ollama model timed out while loading. It should be warm now — please retry."
            elif err.code == "unavailable":
                friendly = (
                    f"Local Ollama model '{self.settings.model_name}' is unavailable. "
                    "Check installed models with `ollama list` or switch Model to Offline mock."
                )
            else:
                friendly = f"Local model provider error ({err.code}); check saved state or retry."
            yield ("error", {"code": err.code, "error": friendly})
        except BaseException:
            try:
                self.store.interrupt(job["id"], run_id)
            except Exception:
                pass
            yield ("error", {"code": "stream_error", "error": "Streaming response failed; check saved state"})
