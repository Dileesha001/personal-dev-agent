"""Evidence-derived projections; model prose is never proof of an action."""
import hashlib
import json

from personal_dev_agent.adapters.models.contract import ToolCall, ContractError
from personal_dev_agent.agent.evidence import validate_result


BUCKETS = ("completed", "simulated", "proposed", "failed", "blocked", "uncertain")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def build_report(snapshot, *, tools=None, approvals=(), job_id=None, in_flight=()):
    """Project stored journal state, or transient events when there is no journal.

    No implemented executor provides live provenance, so completed is always empty.
    A simulated receipt may contain simulated check/diff/PR fixtures; these remain
    explicitly unverified and cannot establish real external work.
    """
    report = {"version": 1, "mode": "simulation", "job_status": snapshot["status"],
              "real_work_verified": False, **{name: [] for name in BUCKETS},
              "evidence": [], "checks": [], "changed_files": [], "pull_requests": []}
    answer = snapshot.get("answer") or {}
    report["advisory"] = {"verified": False, "questions": list(answer.get("questions", [])),
                          "plans": list(answer.get("planned", []))}
    # Preserve only explicitly unverified notes when reprojecting a server-rendered
    # answer. Never import classifications or evidence from a cached report.
    if snapshot.get("report_json"):
        cached = json.loads(snapshot["report_json"]).get("advisory", {})
        if cached.get("verified") is False:
            report["advisory"] = {"verified": False, "questions": list(cached.get("questions", [])),
                                  "plans": list(cached.get("plans", []))}
    events = {event["call"]["call_id"]: event for event in snapshot.get("executions", [])}
    calls = {call["call_id"]: call for message in snapshot.get("messages", [])
             for call in message.get("tool_calls", [])}
    calls.update({key: event["call"] for key, event in events.items()})
    if tools is None:
        tools = []
        for call_id, call in calls.items():
            event = events.get(call_id)
            result = json.loads(event["result_json"]) if event else None
            state = ("in_progress" if call_id in in_flight else "proposed") if event is None else (
                "succeeded" if event["executed"] and result.get("ok") is True else
                "failed" if event["executed"] else "denied")
            tools.append({**call, "state": state, "result_json": None if result is None else _json(result)})
    for attempt in tools:
        call = {key: attempt[key] for key in ("call_id", "name", "arguments_json")}
        state = attempt["state"]
        result = json.loads(attempt["result_json"]) if attempt.get("result_json") else None
        matching = []
        for approval in approvals:
            # Current plans contain exactly one approval-requiring step. Scope
            # matching is by the blocked execution, not model-selected text.
            event = events.get(call["call_id"])
            if event and json.loads(event["result_json"]).get("error") == "approval_required":
                matching.append(approval)
        reason = result.get("error") if result else None
        validated = None
        if result is not None and reason in {None, "tool_failed"}:
            try:
                validated = validate_result({key: value for key, value in result.items() if key != "error"}, ToolCall(**call))
            except ContractError:
                reason = "invalid_tool_result"
        if state in {"in_progress", "uncertain"}:
            bucket, reason = "uncertain", "outcome_unconfirmed"
        elif state == "succeeded" and validated is not None and validated["ok"] is True:
            bucket = "simulated"
        elif state == "failed" or (state == "succeeded" and validated is None):
            bucket, reason = "failed", reason or "tool_failed"
        elif reason == "approval_required" and (not matching or matching[-1]["status"] in {"pending", "approved"}):
            bucket = "proposed"
        elif state == "proposed" and snapshot["status"] in {"running", "queued", "approval_required"}:
            bucket, reason = "proposed", "not_dispatched"
        else:
            bucket = "blocked"
            reason = ("approval_" + matching[-1]["status"]) if matching else reason or snapshot["status"]
        evidence_id = hashlib.sha256(_json({"call": call, "state": state, "result": result}).encode()).hexdigest()
        href = f"/api/jobs/{job_id}/evidence/{evidence_id}" if job_id else None
        receipt = {"id": evidence_id, "kind": "tool_receipt", "call_id": call["call_id"], "mode": "simulation",
                   "verified_external": False, "dispatch_state": state, "result": result, "href": href}
        report["evidence"].append(receipt)
        action = {"call_id": call["call_id"], "tool": call["name"], "arguments": json.loads(call["arguments_json"]),
                  "reason": reason, "evidence_ids": [evidence_id], "approval_ids": [a["id"] for a in matching]}
        report[bucket].append(action)
        # Artifacts are accepted only with a validated, dispatched receipt. Their
        # explicit simulation provenance survives even when the tool failed.
        if validated is not None and state in {"succeeded", "failed"}:
            for index, artifact in enumerate(validated.get("artifacts", [])):
                artifact_id = hashlib.sha256(f"{evidence_id}:{index}".encode()).hexdigest()
                record = {"id": artifact_id, "kind": artifact["kind"], "mode": "simulation",
                          "verified_external": False, "call_id": call["call_id"], "data": artifact,
                          "href": f"/api/jobs/{job_id}/evidence/{artifact_id}" if job_id else None}
                if artifact["kind"] == "check":
                    record["outcome"] = "passed" if artifact["exit_code"] == 0 else "failed"
                report["evidence"].append(record)
                action["evidence_ids"].append(artifact_id)
                category = {"check": "checks", "changed_file": "changed_files", "pull_request": "pull_requests"}[artifact["kind"]]
                report[category].append(record)
    report["stop_reason"] = snapshot.get("error_code") or (
        None if snapshot["status"] in {"completed", "running", "queued"} else snapshot["status"])
    return report


def render_report(report):
    lines = [f"SIMULATION: job status={report['job_status']}; no real external work is verified."]
    for bucket in BUCKETS:
        lines.append(f"{bucket.capitalize()}: {len(report[bucket])}")
        for action in report[bucket]:
            # JSON quoting keeps model-supplied identifiers/control characters data.
            label = _json({"tool": action["tool"], "call_id": action["call_id"], "reason": action["reason"]})
            receipt = next(item for item in report["evidence"] if item["id"] == action["evidence_ids"][0])
            reference = receipt["href"] or "evidence:" + receipt["id"]
            lines.append(f"  {label} [receipt]({reference})")
    if report["stop_reason"]:
        lines.append("Stopped: " + _json(report["stop_reason"]))
    lines.append(f"Simulated artifacts: checks={len(report['checks'])}, changed files={len(report['changed_files'])}, "
                 f"PR identifiers={len(report['pull_requests'])}. No real checks, file edits or PRs verified.")
    for artifact in report["checks"] + report["changed_files"] + report["pull_requests"]:
        label = artifact["kind"]
        if label == "check":
            label += " outcome=" + artifact["outcome"] + " exit_code=" + str(artifact["data"]["exit_code"])
        # Link to the local evidence, never a simulated external PR URL.
        lines.append(f"  Simulated {label} [evidence]({artifact['href'] or 'evidence:' + artifact['id']})")
    if report["advisory"]["questions"]:
        lines.append("Model questions (unverified; not execution evidence): " + _json(report["advisory"]["questions"]))
    if report["advisory"]["plans"]:
        lines.append("Model plans (unverified; not executed): " + _json(report["advisory"]["plans"]))
    return "\n".join(lines)
