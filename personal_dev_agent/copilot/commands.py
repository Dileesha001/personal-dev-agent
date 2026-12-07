"""Voice and text command parser & dispatcher for JARVIS Dev Copilot."""
import re
import uuid

from personal_dev_agent.copilot.flow import DevCopilot
from personal_dev_agent.copilot.publication import CopilotPublicationBridge


_RUN_TESTS_RE = re.compile(r"^(?:please\s+)?(?:run|check|execute)(?:\s+the)?(?:\s+unit)?\s+tests?$", re.IGNORECASE)
_SUMMARIZE_DIFF_RE = re.compile(
    r"^(?:please\s+)?(?:summarise|summarize|review|show)(?:\s+the)?(?:\s+saved)?\s+diff(?:\s+(?:for|of)\s+([a-f0-9]{32}))?$",
    re.IGNORECASE,
)
_INSPECT_REPO_RE = re.compile(
    r"^(?:(?:please\s+)?(?:inspect|check|show)(?:\s+the)?\s+(?:repo|repository)(?:\s+status)?|repo\s+status)$",
    re.IGNORECASE,
)
_PREPARE_PR_RE = re.compile(
    r"^(?:please\s+)?(?:prepare|create)(?:\s+a)?\s+draft\s+pr(?:\s+(?:for|of)\s+([a-f0-9]{32}))?$",
    re.IGNORECASE,
)
_FIX_TASK_RE = re.compile(
    r"^(?:please\s+)?(?:ask\s+jarvis\s+to\s+)?fix(?:\s+(?:the|failing))?\s+(.+)$",
    re.IGNORECASE,
)


def parse_dev_command(text: str) -> dict | None:
    """Parse spoken or typed developer commands; return None for normal conversation."""
    if not isinstance(text, str):
        return None
    cleaned = re.sub(r"\s+", " ", text.strip())
    cleaned = re.sub(r"^(?:hey\s+)?jarvis[\s,:\-]+", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.rstrip(".!?").strip()
    if not cleaned:
        return None

    if _RUN_TESTS_RE.fullmatch(cleaned):
        return {"action": "run_tests"}

    m_diff = _SUMMARIZE_DIFF_RE.fullmatch(cleaned)
    if m_diff:
        return {"action": "summarize_diff", "job_id": m_diff.group(1)}

    if _INSPECT_REPO_RE.fullmatch(cleaned):
        return {"action": "inspect_repo"}

    m_pr = _PREPARE_PR_RE.fullmatch(cleaned)
    if m_pr:
        return {"action": "prepare_pr", "job_id": m_pr.group(1)}

    m_fix = _FIX_TASK_RE.fullmatch(cleaned)
    if m_fix and len(m_fix.group(1).strip()) >= 3:
        return {"action": "propose_fix", "task": m_fix.group(1).strip()}

    return None


def handle_dev_command(
    text: str,
    copilot: DevCopilot,
    *,
    publication_bridge: CopilotPublicationBridge | None = None,
    base_branch: str = "main",
) -> dict | None:
    """Execute read-only/advisory dev commands from text or voice (never auto-approves PRs)."""
    parsed = parse_dev_command(text)
    if parsed is None:
        return None
    action = parsed["action"]

    if action == "run_tests":
        res = copilot.run_tests()
        spoken = (
            f"All {res['test_count']} unit tests passed in the isolated worker."
            if res["ok"]
            else f"Unit tests finished with status {res['status']} and exit code {res['exit_code']}."
        )
        return {
            "handled": True,
            "action": action,
            "text": res["summary_text"],
            "spoken_text": spoken,
            "data": res,
        }

    if action == "summarize_diff":
        review = copilot.review_diff(parsed.get("job_id"))
        count = len(review["changed_files"])
        spoken = (
            f"Diff summary ready for job {review['job_id'][:8]}: "
            f"{count} changed file{'s' if count != 1 else ''}, status {review['status']}."
        )
        return {
            "handled": True,
            "action": action,
            "text": review["summary_text"],
            "spoken_text": spoken,
            "data": review,
        }

    if action == "inspect_repo":
        info = copilot.inspect_repository()
        msg = (
            f"Repository {info['workspace']} on branch {info['branch']} at {info['base_sha'][:12]} "
            f"({len(info['tracked_files'])} tracked files)."
        )
        spoken = f"Repository inspected on branch {info['branch']}; {len(info['tracked_files'])} tracked files."
        return {
            "handled": True,
            "action": action,
            "text": msg,
            "spoken_text": spoken,
            "data": info,
        }

    if action == "prepare_pr":
        if publication_bridge is None:
            raise ValueError("publication_bridge is required to prepare a draft PR")
        job_id = parsed.get("job_id")
        if not job_id:
            runs = copilot.dev_service.journal.list()
            if not runs:
                raise ValueError("No saved development job available for draft PR")
            job_id = runs[-1]["id"]
        review = copilot.review_diff(job_id)
        prepared = publication_bridge.prepare_draft_pr(
            job_id,
            request_id="voice-" + uuid.uuid4().hex[:12],
            base_branch=base_branch,
            title=f"JARVIS fix for job {job_id[:8]}",
            summary=review["summary_text"],
        )
        msg = (
            f"Draft PR plan {prepared['plan']['id']} prepared (status={prepared['decision']}). "
            f"Exact approval with digest {prepared['digest'][:12]} is required before publishing."
        )
        spoken = "Draft pull request plan prepared. Waiting for your explicit approval before publishing."
        return {
            "handled": True,
            "action": action,
            "text": msg,
            "spoken_text": spoken,
            "data": prepared,
        }

    # propose_fix requires explicit scope when called interactively without preset paths
    msg = (
        f"Received fix request ({parsed['task']}). Specify allowed read_paths and write_paths "
        "in the Dev Copilot flow to run isolated checks before review."
    )
    return {
        "handled": True,
        "action": action,
        "text": msg,
        "spoken_text": "Ready to prepare that fix once you confirm the allowed file scope.",
        "data": parsed,
    }
