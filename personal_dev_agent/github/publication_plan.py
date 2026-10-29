"""Bind a durable worker result to an exact, reviewable publication proposal."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile
import uuid

from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.worker.development import _git, _snapshot, _check_store
from personal_dev_agent.worker.docker import CHECK_COMMAND
from .auth import GitHubError, REPOSITORY, REPOSITORY_ID, OWNER_ID
from .reader import APP_ID, INSTALLATION_ID, file_path, sha


class PublicationError(GitHubError):
    pass


def canonical(value):
    try:
        text = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        if len(text.encode()) > 2_097_152:
            raise ValueError
        return text
    except (TypeError, ValueError, RecursionError):
        raise PublicationError("publication_invalid_record") from None


def digest(value):
    return hashlib.sha256((value if isinstance(value, str) else canonical(value)).encode()).hexdigest()


def object_sha(kind, raw):
    return hashlib.sha1(kind.encode() + b" " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def branch(value, *, agent=False):
    expression = r"agent/[A-Za-z0-9_-]{1,80}" if agent else r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,79}"
    if not isinstance(value, str) or not re.fullmatch(expression, value) or ".." in value or value.endswith("."):
        raise PublicationError("publication_invalid_branch")
    return value


def _text(value, limit):
    if (not isinstance(value, str) or not value.strip() or len(value.encode()) > limit
            or "\r" in value or "\0" in value or SecretRedactor().clean(value) != value):
        raise PublicationError("publication_sensitive_or_invalid_text")
    return value


def build_plan(report, workspace, *, owner_id, base_branch, title, summary, plan_id=None, created_at=None):
    """Trusted call only: report must be loaded from the owner development journal.

    Rebuild the exact Git index/diff/tree and validate receipt/source digests.
    No source code is executed; validation evidence comes from the worker job.
    """
    try:
        return _build_plan(report, workspace, owner_id=owner_id, base_branch=base_branch,
                           title=title, summary=summary, plan_id=plan_id, created_at=created_at)
    except (KeyError, TypeError, AttributeError, IndexError, UnicodeError):
        raise PublicationError("publication_invalid_worker_evidence") from None


def _build_plan(report, workspace, *, owner_id, base_branch, title, summary, plan_id, created_at):
    title, summary = _text(title, 200), _text(summary, 4000)
    if "\n" in title:
        raise PublicationError("publication_invalid_title")
    branch(base_branch)
    if (not isinstance(report, dict) or report.get("status") != "completed"
            or report.get("mode") != "isolated_local" or report.get("repository") != REPOSITORY
            or report.get("publication") != "not_published" or report.get("source_untouched") is not True
            or report.get("checkout_cleaned") is not True or report.get("cancel_requested", False)
            or any(r.get("state") != "cleaned" for r in report.get("resources", []))):
        raise PublicationError("publication_completed_clean_worker_job_required")
    base_sha, expected_tree = sha(report["base_sha"]), sha(report["tree_sha"])
    sha(report["commit_sha"])
    if not re.fullmatch(r"[a-f0-9]{32}", report["job_id"]):
        raise PublicationError("publication_invalid_worker_id")
    changes = report["changed_files"]
    if not isinstance(changes, list) or not 1 <= len(changes) <= 30:
        raise PublicationError("publication_invalid_patch")
    if digest(report["diff"]) != report["patch_digest"]:
        raise PublicationError("publication_patch_digest_mismatch")
    read_paths, write_paths = report["read_paths"], report["write_paths"]
    if (not isinstance(read_paths, list) or not 1 <= len(read_paths) <= 90
            or len(set(read_paths)) != len(read_paths) or not isinstance(write_paths, list)
            or not 1 <= len(write_paths) <= 30 or len(set(write_paths)) != len(write_paths)):
        raise PublicationError("publication_invalid_file_scope")
    for path in [*read_paths, *write_paths]:
        file_path(path)
        if path.casefold().startswith(".github/workflows/"):
            raise PublicationError("publication_workflow_change_denied")
    workspace = Path(workspace).resolve(strict=True)
    _check_store(workspace)
    files = []
    with tempfile.TemporaryDirectory(prefix="pda-publication-review-") as temporary:
        temporary = Path(temporary).resolve()
        hooks, checkout = temporary / "empty-hooks", temporary / "checkout"
        hooks.mkdir()
        original, modes = _snapshot(workspace, hooks, base_sha, tuple(read_paths))
        if any(SecretRedactor().clean(value) != value for value in original.values()):
            raise PublicationError("publication_sensitive_source_denied")
        final = dict(original)
        seen = set()
        _git(temporary, hooks, "clone", "--local", "--no-hardlinks", "--no-checkout", "--no-tags",
             "--template=" + str(hooks), "--", str(workspace), str(checkout))
        _git(checkout, hooks, "read-tree", base_sha)
        base_tree = sha(_git(checkout, hooks, "rev-parse", base_sha + "^{tree}").decode().strip())
        for item in changes:
            path, content = item["path"], item["content"]
            file_path(path)
            if path in seen or path not in write_paths:
                raise PublicationError("publication_patch_outside_scope")
            seen.add(path)
            before = original.get(path)
            if (item["before_sha256"] != (None if before is None else digest(before))
                    or item["after_sha256"] != (None if content is None else digest(content))
                    or content == before or (content is not None and (not isinstance(content, str)
                        or len(content.encode()) > 65536 or SecretRedactor().clean(content) != content))):
                raise PublicationError("publication_file_hash_or_content_mismatch")
            # Existing unread entries cannot be overwritten as additions.
            existing = _git(checkout, hooks, "ls-tree", "-z", base_sha, "--", path)
            if existing and path not in original:
                raise PublicationError("publication_existing_target_not_read")
            mode = modes.get(path, "100644")
            blob = None if content is None else object_sha("blob", content.encode())
            if content is None:
                final.pop(path, None)
                record = "0 " + "0" * 40 + "\t" + path + "\n"
            else:
                final[path] = content
                actual = _git(checkout, hooks, "hash-object", "-w", "--no-filters", "--stdin", data=content.encode()).decode().strip()
                if actual != blob:
                    raise PublicationError("publication_blob_hash_mismatch")
                record = mode + " " + blob + "\t" + path + "\n"
            _git(checkout, hooks, "update-index", "--index-info", data=record.encode())
            files.append({"path": path, "mode": mode, "type": "blob", "sha": blob, "content": content,
                          "before_sha256": item["before_sha256"], "after_sha256": item["after_sha256"]})
        actual_tree = _git(checkout, hooks, "write-tree").decode().strip()
        actual_diff = _git(checkout, hooks, "diff", "--cached", "--no-ext-diff", "--no-textconv",
                           "--no-renames", base_sha, "--").decode("utf-8")
        changed = set(filter(None, _git(checkout, hooks, "diff", "--cached", "--name-only", "-z", base_sha).decode().split("\0")))
        if actual_tree != expected_tree or actual_diff != report["diff"] or changed != seen:
            raise PublicationError("publication_tree_or_diff_mismatch")
    checks = report["checks"]
    phases = [c["phase"] for c in checks]
    if phases not in (["baseline", "final"], ["baseline", "regression", "final"]):
        raise PublicationError("publication_validation_phases_required")
    regression = dict(original)
    for item in files:
        if item["path"].startswith("tests/"):
            if item["content"] is None:
                raise PublicationError("publication_test_deletion_denied")
            regression[item["path"]] = item["content"]
    sources = {"baseline": original, "regression": regression, "final": final}
    minimum = 1
    for check in checks:
        failed = check["phase"] == "regression"
        if (check["id"] != digest({k: v for k, v in check.items() if k != "id"})
                or check["command"] != list(CHECK_COMMAND) or check["cleanup_confirmed"] is not True
                or check.get("artifact_error") is not None or check["mode"] != "isolated_local"
                or check["exit_code"] != (1 if failed else 0)
                or check["status"] != ("failed" if failed else "completed")
                or type(check["reported_test_count"]) is not int or check["reported_test_count"] < minimum
                or check["source_digest"] != digest(sources[check["phase"]])):
            raise PublicationError("publication_check_evidence_mismatch")
        minimum = check["reported_test_count"]
    plan_id = uuid.uuid4().hex if plan_id is None else plan_id
    if not isinstance(plan_id, str) or not re.fullmatch(r"[a-f0-9]{32}", plan_id):
        raise PublicationError("publication_invalid_id")
    timestamp = datetime.now(timezone.utc).replace(microsecond=0) if created_at is None else datetime.fromisoformat(created_at)
    if timestamp.tzinfo is None:
        raise PublicationError("publication_invalid_timestamp")
    timestamp = timestamp.astimezone(timezone.utc).replace(microsecond=0)
    date = timestamp.isoformat().replace("+00:00", "Z")
    message = title + "\n\nPersonal Dev Agent publication " + plan_id + "\n"
    identity = "Personal Dev Agent <agent@localhost> " + str(int(timestamp.timestamp())) + " +0000"
    raw_commit = ("tree " + expected_tree + "\nparent " + base_sha + "\nauthor " + identity
                  + "\ncommitter " + identity + "\n\n" + message).encode()
    body = summary + "\n\nValidation in the isolated local worker:\n" + "\n".join(
        "- " + c["phase"] + ": exit " + str(c["exit_code"]) + ", " + str(c["reported_test_count"])
        + " tests; receipt `" + c["id"] + "`." for c in checks)
    body += "\n\nPatch SHA-256: `" + report["patch_digest"] + "`.\n\n<!-- personal-dev-agent-publication:" + plan_id + " -->"
    return {"version": 1, "policy_version": 1, "mode": "prepared_github_publication", "id": plan_id,
            "execution_mode": "offline_publication", "live_writes_authorized": False,
            "owner_id": owner_id, "github_owner_id": OWNER_ID, "app_id": APP_ID, "installation_id": INSTALLATION_ID,
            "repository": REPOSITORY, "repository_id": REPOSITORY_ID, "base_branch": base_branch,
            "base_sha": base_sha, "base_tree_sha": base_tree, "branch": "agent/publish-" + plan_id,
            "tree_sha": expected_tree, "commit_sha": object_sha("commit", raw_commit),
            "commit": {"message": message, "tree": expected_tree, "parents": [base_sha],
                       "author": {"name": "Personal Dev Agent", "email": "agent@localhost", "date": date},
                       "committer": {"name": "Personal Dev Agent", "email": "agent@localhost", "date": date}},
            "title": title, "body": body, "draft": True, "files": sorted(files, key=lambda v: v["path"]),
            "diff": report["diff"], "patch_digest": report["patch_digest"], "created_at": timestamp.isoformat(),
            "development_job_id": report["job_id"], "development_report_digest": digest(report),
            "worker_commit_sha": report["commit_sha"], "checks": checks}
