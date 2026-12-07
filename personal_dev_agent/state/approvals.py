"""Transactional review, decisions and single-use claims for simulated writes."""
from datetime import timedelta
import hashlib
import json
import uuid
from personal_dev_agent.agent.reports import build_report, render_report


class ApprovalWorkflow:
    def invalidate_approval(self, approval_id):
        from .store import _now, _stamp
        with self._connection() as db:
            approval = self._approval(db, approval_id)
            job = self._job(db, approval["job_id"])
            if approval["status"] in {"pending", "approved"} and job["status"] == "approval_required":
                db.execute("UPDATE approvals SET status='invalidated' WHERE id=?", (approval_id,))
                db.execute("INSERT INTO approval_events(approval_id,decision,created_at) VALUES(?,?,?)",
                           (approval_id, "invalidated", _stamp(_now())))

    # Imported locally to keep the store's schema and error types in one module.
    def _approval(self, db, approval_id):
        from .store import _id, StateError
        row = db.execute("SELECT a.* FROM approvals a JOIN jobs j ON j.id=a.job_id "
                         "WHERE a.id=? AND j.owner_id=?", (_id(approval_id), self.owner_id)).fetchone()
        if row is None:
            raise StateError("Approval not found")
        return row

    def _review(self, db, approval_id):
        from .store import _json, StateConflict
        approval = self._approval(db, approval_id)
        job = self._job(db, approval["job_id"])
        plan = db.execute("SELECT * FROM plans WHERE id=? AND job_id=?",
                          (approval["plan_id"], job["id"])).fetchone()
        if plan is None:
            raise StateConflict("Approval plan is unavailable")
        payload = json.loads(plan["payload_json"])
        digest = hashlib.sha256(_json(payload).encode()).hexdigest()
        if (digest != plan["digest"] or digest != approval["plan_digest"]
                or plan["version"] != approval["plan_version"]
                or payload.get("version") != plan["version"]
                or payload.get("job_id") != job["id"] or payload.get("owner_id") != self.owner_id
                or payload.get("scope") != json.loads(job["scope_json"])):
            raise StateConflict("Approval plan binding is invalid")
        return approval, job, payload

    def review_approval(self, approval_id):
        self.recover_interrupted()
        with self._connection(write=False) as db:
            approval, job, payload = self._review(db, approval_id)
            result = dict(approval)
            effects = ("LOCAL ACTION: approved execution will run this exact local tool in your workspace."
                       if payload.get("mode") == "local"
                       else "SIMULATION ONLY: validate the exact arguments and produce a receipt; "
                            "no branch, commit or pull request is created.")
            result.update(plan=payload, job_status=job["status"], effects=effects)
            result["events"] = [dict(row) for row in db.execute(
                "SELECT decision,created_at FROM approval_events WHERE approval_id=? ORDER BY id", (approval_id,))]
            return result

    def _validate_dispatch(self, db, approval, job, payload, scope):
        from pathlib import Path
        from personal_dev_agent.adapters.models.contract import ToolCall
        from personal_dev_agent.agent.tools import CATALOGUE
        from .store import StateConflict
        try:
            is_local = scope.get("tool_registry") == "local"
            expected_mode = "local" if is_local else "simulation"
            if (payload.get("mode") != expected_mode or payload.get("policy_version") != 1
                    or payload.get("reviewable") is not True or payload["scope"] != scope
                    or scope["mode"] != expected_mode or len(payload["steps"]) != 1
                    or type(payload.get("remaining_execution_seconds")) not in (int, float)
                    or not 0 < payload["remaining_execution_seconds"] <= scope["limits"]["job_timeout_seconds"]):
                raise ValueError
            call = ToolCall(**payload["steps"][0])
            if is_local:
                from personal_dev_agent.tools import ToolContext, build_default_registry
                registry = build_default_registry()
                spec = registry.get(call.name)
                if spec is None or not spec.requires_approval or call.name not in scope["operations"]:
                    raise ValueError
                registry.validate_call(call.name, call.arguments, ToolContext(workspace=Path(scope["workspace"])))
            else:
                tool = CATALOGUE[call.name]
                if tool.risk != "write" or call.name not in scope["operations"]:
                    raise ValueError
                tool.validate(call.arguments, frozenset(scope["repositories"]))
            attempt = db.execute("SELECT * FROM tool_attempts WHERE job_id=? AND call_id=?",
                                 (job["id"], call.call_id)).fetchone()
            if (attempt is None or attempt["state"] != "denied" or attempt["name"] != call.name
                    or attempt["arguments_json"] != call.arguments_json
                    or json.loads(attempt["result_json"]).get("error") != "approval_required"):
                raise ValueError
            snapshot = json.loads(job["snapshot_json"])
            proposed = [item for message in snapshot["messages"] for item in message.get("tool_calls", [])]
            if payload["steps"][0] not in proposed:
                raise ValueError
            # The proposal was already counted by the bounded loop; resuming it
            # makes no further model calls and consumes no additional tool slot.
            if (snapshot["tool_calls"] > scope["limits"]["max_tool_calls"]
                    or snapshot["accounted_tokens"] > scope["limits"]["max_job_tokens"]):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise StateConflict("Plan is stale, redacted, out of scope or already dispatched") from None
        return call

    def decide_approval(self, approval_id, *, decision, digest, version, scope):
        from .store import StateConflict, StateError, _now, _stamp
        if decision not in {"approved", "rejected", "revoked"}:
            raise StateError("Invalid approval decision")
        self.recover_interrupted()
        with self._connection() as db:
            approval, job, payload = self._review(db, approval_id)
            if (digest != approval["plan_digest"] or type(version) is not int
                    or version != approval["plan_version"]):
                raise StateConflict("Review the current exact plan before deciding")
            allowed = {"pending", "approved"} if decision == "revoked" else {"pending"}
            if approval["status"] not in allowed or approval["expires_at"] <= _stamp(_now()):
                raise StateConflict("Approval decision is no longer available")
            if decision == "revoked" and job["status"] != "approval_required":
                raise StateConflict("A claimed action cannot be revoked or undone")
            if decision == "approved":
                self._validate_dispatch(db, approval, job, payload, scope)
                if job["status"] != "approval_required":
                    raise StateConflict("Job is no longer awaiting approval")
            db.execute("UPDATE approvals SET status=? WHERE id=?", (decision, approval_id))
            db.execute("INSERT INTO approval_events(approval_id,decision,created_at) VALUES(?,?,?)",
                       (approval_id, decision, _stamp(_now())))
        return self.review_approval(approval_id)

    def claim_approved_step(self, approval_id, *, scope):
        from .store import StateConflict, _now, _stamp
        self.recover_interrupted()
        with self._connection() as db:
            approval, job, payload = self._review(db, approval_id)
            if (approval["status"] != "approved" or approval["expires_at"] <= _stamp(_now())
                    or job["status"] != "approval_required"):
                raise StateConflict("A current unused approval is required")
            call = self._validate_dispatch(db, approval, job, payload, scope)
            if db.execute("SELECT id FROM jobs WHERE conversation_id=? AND status IN ('queued','running')",
                          (job["conversation_id"],)).fetchone():
                raise StateConflict("Conversation already has an active job")
            now = _now()
            run_id = uuid.uuid4().hex
            db.execute("UPDATE jobs SET status='running',run_id=?,lease_until=?,updated_at=? WHERE id=?",
                       (run_id, _stamp(now + timedelta(seconds=scope["limits"]["job_timeout_seconds"] + 30)),
                        _stamp(now), job["id"]))
            db.execute("UPDATE tool_attempts SET state='in_progress',updated_at=? WHERE job_id=? AND call_id=?",
                       (_stamp(now), job["id"], call.call_id))
            db.execute("INSERT INTO approval_events(approval_id,decision,created_at) VALUES(?,?,?)",
                       (approval_id, "dispatch_claimed", _stamp(now)))
            return job["id"], run_id, call, json.loads(job["snapshot_json"])

    def finish_approved_step(self, approval_id, run_id, call, result, *, status):
        from .store import StateConflict, _json, _now, _stamp
        with self._connection() as db:
            approval = self._approval(db, approval_id)
            job = self._job(db, approval["job_id"])
            if job["status"] != "running" or job["run_id"] != run_id or job["lease_until"] <= _stamp(_now()):
                raise StateConflict("Dispatch lease is inactive")
            result = self.redactor.clean(result)
            snapshot = json.loads(job["snapshot_json"])
            snapshot["status"] = status
            snapshot["error_code"] = result.get("error")
            for event in snapshot["executions"]:
                if event["call"]["call_id"] == call.call_id:
                    event.update(result_json=_json(result), executed=True)
            for message in snapshot["messages"]:
                if message.get("role") == "tool" and message.get("call_id") == call.call_id:
                    message["content"] = _json(result)
            # A deterministic receipt cannot invent further model-selected work.
            text = result.get("evidence", "SIMULATION: dispatch did not complete; no automatic retry")
            snapshot["answer"] = {"text": text, "completed": [],
                                  "planned": [], "questions": []}
            now = _stamp(_now())
            # A model batch can include further proposals after the first write.
            # Approval covers one exact step; close the rest without dispatch.
            for attempt in db.execute("SELECT * FROM tool_attempts WHERE job_id=? AND state='proposed'",
                                      (job["id"],)).fetchall():
                denied = _json({"ok": False, "error": "not_approved"})
                extra = {key: attempt[key] for key in ("call_id", "name", "arguments_json")}
                snapshot["executions"].append({"call": extra, "result_json": denied, "executed": False})
                snapshot["messages"].append({"role": "tool", "content": denied, "call_id": attempt["call_id"], "tool_calls": []})
                db.execute("UPDATE tool_attempts SET state='denied',result_json=?,updated_at=? WHERE job_id=? AND call_id=?",
                           (denied, now, job["id"], attempt["call_id"]))
            db.execute("UPDATE tool_attempts SET state=?,result_json=?,updated_at=? WHERE job_id=? AND call_id=?",
                       ("succeeded" if status == "completed" else
                        "failed" if status in {"tool_failures", "invalid_response"} else "uncertain",
                        _json(result), now, job["id"], call.call_id))
            tools = [dict(row) for row in db.execute("SELECT * FROM tool_attempts WHERE job_id=?", (job["id"],))]
            report = build_report(snapshot, tools=tools, job_id=job["id"])
            snapshot["report_json"] = _json(report)
            snapshot["answer"]["text"] = render_report(report)
            snapshot["messages"].append({"role": "assistant", "content": snapshot["answer"]["text"], "tool_calls": [], "call_id": None})
            db.execute("UPDATE jobs SET status=?,snapshot_json=?,updated_at=? WHERE id=?",
                       (status, _json(snapshot), now, job["id"]))
            db.execute("DELETE FROM messages WHERE job_id=?", (job["id"],))
            for position, message in enumerate(snapshot["messages"]):
                db.execute("INSERT INTO messages VALUES(?,?,?)", (job["id"], position, _json(message)))
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, job["conversation_id"]))
            db.execute("INSERT INTO approval_events(approval_id,decision,created_at) VALUES(?,?,?)",
                       (approval_id, "dispatch_" + status, now))
