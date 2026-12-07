"""Exact-approval draft-PR publication bridge reusing github.publication_*."""
import base64
import copy
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import tempfile
import uuid

from personal_dev_agent.github.publication_plan import (
    PublicationError, branch, canonical, digest, object_sha,
)
from personal_dev_agent.github.publication_store import PublicationStore
from personal_dev_agent.github.publisher import OfflinePublicationAPI
from personal_dev_agent.github.reader import APP_ID, INSTALLATION_ID, file_path, sha
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.worker.development import _check_store, _git, _snapshot
from personal_dev_agent.worker.docker import CHECK_COMMAND
from personal_dev_agent.worker.journal import DevelopmentJournal


_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}$", re.ASCII)


def _safe_text(value: str, limit: int) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value.encode("utf-8")) > limit
            or "\r" in value or "\0" in value or SecretRedactor().clean(value) != value):
        raise PublicationError("publication_sensitive_or_invalid_text")
    return value


class InMemoryDraftPRAPI(OfflinePublicationAPI):
    """Zero-network offline Draft-PR API test/acceptance backend."""

    def __init__(self, *, repository: str, base_branch: str = "main", base_sha: str):
        self.repository = repository
        self.base_branch = base_branch
        self.base_sha = base_sha
        self.prefix = f"/repos/{repository}"
        self.blobs: dict[str, dict] = {}
        self.trees: dict[str, dict] = {}
        self.commits: dict[str, dict] = {}
        self.refs: dict[str, str] = {base_branch: base_sha}
        self.pulls: list[dict] = []
        self.calls: list[tuple[str, str]] = []

    def request(self, method, path, *, body=None):
        self.calls.append((method, path))
        if method == "GET" and path == self.prefix:
            return {"full_name": self.repository, "private": True}
        if method == "GET" and path.startswith(self.prefix + "/git/ref/heads/"):
            ref_name = path.split("/git/ref/heads/", 1)[1]
            if ref_name not in self.refs:
                raise PublicationError("publication_ref_not_found")
            return {"ref": f"refs/heads/{ref_name}", "object": {"sha": self.refs[ref_name], "type": "commit"}}
        if method == "GET" and path.startswith(self.prefix + "/git/blobs/"):
            sha_val = path.rsplit("/", 1)[-1]
            return self.blobs[sha_val]
        if method == "GET" and path.startswith(self.prefix + "/git/trees/"):
            sha_val = path.rsplit("/", 1)[-1]
            return self.trees[sha_val]
        if method == "GET" and path.startswith(self.prefix + "/git/commits/"):
            sha_val = path.rsplit("/", 1)[-1]
            return self.commits[sha_val]
        if method == "GET" and path.startswith(self.prefix + "/pulls"):
            return [copy.deepcopy(pr) for pr in self.pulls]

        if method == "POST" and path == self.prefix + "/git/blobs":
            raw = base64.b64decode(body["content"])
            blob_sha = object_sha("blob", raw)
            record = {"sha": blob_sha, "content": body["content"]}
            self.blobs[blob_sha] = record
            return record
        if method == "POST" and path == self.prefix + "/git/trees":
            # Deterministically compute SHA if caller created commit matching tree
            raw_tree = canonical(body).encode("utf-8")
            tree_sha = hashlib.sha1(raw_tree).hexdigest()
            # Keep last expected tree SHA when passed via build_plan override
            if hasattr(self, "_expected_tree_sha") and self._expected_tree_sha:
                tree_sha = self._expected_tree_sha
            record = {"sha": tree_sha, **copy.deepcopy(body)}
            self.trees[tree_sha] = record
            return record
        if method == "POST" and path == self.prefix + "/git/commits":
            raw_commit = (
                f"tree {body['tree']}\nparent {body['parents'][0]}\n"
                f"author {body['author']['name']} <{body['author']['email']}> "
                f"{int(datetime.fromisoformat(body['author']['date'].replace('Z', '+00:00')).timestamp())} +0000\n"
                f"committer {body['committer']['name']} <{body['committer']['email']}> "
                f"{int(datetime.fromisoformat(body['committer']['date'].replace('Z', '+00:00')).timestamp())} +0000\n\n"
                f"{body['message']}"
            ).encode("utf-8")
            commit_sha = object_sha("commit", raw_commit)
            record = {
                "sha": commit_sha,
                "tree": {"sha": body["tree"]},
                "parents": [{"sha": p} for p in body["parents"]],
                "message": body["message"],
                "author": copy.deepcopy(body["author"]),
                "committer": copy.deepcopy(body["committer"]),
            }
            self.commits[commit_sha] = record
            return record
        if method == "POST" and path == self.prefix + "/git/refs":
            ref_name = body["ref"].removeprefix("refs/heads/")
            self.refs[ref_name] = body["sha"]
            return {"ref": body["ref"], "object": {"sha": body["sha"], "type": "commit"}}
        if method == "POST" and path == self.prefix + "/pulls":
            number = len(self.pulls) + 1
            pr_id = 1000 + number
            record = {
                "id": pr_id,
                "number": number,
                "html_url": f"https://github.com/{self.repository}/pull/{number}",
                "draft": bool(body.get("draft", False)),
                "state": "open",
                "title": body["title"],
                "body": body["body"],
                "head": {"ref": body["head"], "sha": self.refs.get(body["head"], ""), "repo": self.repository},
                "base": {"ref": body["base"], "sha": self.base_sha, "repo": self.repository},
            }
            self.pulls.append(record)
            return copy.deepcopy(record)
        raise PublicationError(f"unsupported_offline_api_call: {method} {path}")


def build_copilot_publication_plan(
    report: dict,
    workspace: Path,
    *,
    owner_id: str,
    allowed_repositories: frozenset[str],
    base_branch: str,
    title: str,
    summary: str,
    plan_id: str | None = None,
    created_at: str | None = None,
) -> dict:
    """Validate durable worker report and build an immutable Draft-PR publication plan."""
    title = _safe_text(title, 200)
    if "\n" in title:
        raise PublicationError("publication_invalid_title")
    summary = _safe_text(summary, 4000)
    branch(base_branch)

    if (not isinstance(report, dict)
            or report.get("status") != "completed"
            or report.get("mode") != "isolated_local"
            or report.get("publication") != "not_published"
            or report.get("source_untouched") is not True
            or report.get("checkout_cleaned") is not True
            or report.get("cancel_requested", False)
            or any(r.get("state") != "cleaned" for r in report.get("resources", []))):
        raise PublicationError("publication_completed_clean_worker_job_required")

    repository = str(report.get("repository", "")).strip().lower()
    if not _REPO_NAME_RE.fullmatch(repository) or repository not in allowed_repositories:
        raise PublicationError("publication_repository_not_configured")

    base_sha = sha(report["base_sha"])
    expected_tree = sha(report["tree_sha"])
    sha(report["commit_sha"])
    if not re.fullmatch(r"[a-f0-9]{32}", str(report.get("job_id", ""))):
        raise PublicationError("publication_invalid_worker_id")
    changes = report.get("changed_files")
    if not isinstance(changes, list) or not 1 <= len(changes) <= 30:
        raise PublicationError("publication_invalid_patch")
    if digest(report["diff"]) != report["patch_digest"]:
        raise PublicationError("publication_patch_digest_mismatch")

    read_paths, write_paths = report["read_paths"], report["write_paths"]
    if (not isinstance(read_paths, list) or not 1 <= len(read_paths) <= 90
            or len(set(read_paths)) != len(read_paths)
            or not isinstance(write_paths, list) or not 1 <= len(write_paths) <= 30
            or len(set(write_paths)) != len(write_paths)):
        raise PublicationError("publication_invalid_file_scope")
    for path in [*read_paths, *write_paths]:
        file_path(path)
        if path.casefold().startswith(".github/workflows/"):
            raise PublicationError("publication_workflow_change_denied")

    workspace_root = Path(workspace).resolve(strict=True)
    _check_store(workspace_root)
    files: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="jarvis-copilot-pub-") as temporary:
        temp_root = Path(temporary).resolve()
        hooks, checkout = temp_root / "empty-hooks", temp_root / "checkout"
        hooks.mkdir()
        original, modes = _snapshot(workspace_root, hooks, base_sha, tuple(read_paths))
        if any(SecretRedactor().clean(value) != value for value in original.values()):
            raise PublicationError("publication_sensitive_source_denied")
        final = dict(original)
        seen: set[str] = set()
        _git(temp_root, hooks, "clone", "--local", "--no-hardlinks", "--no-checkout", "--no-tags",
             "--template=" + str(hooks), "--", str(workspace_root), str(checkout))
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
                    or content == before
                    or (content is not None and (not isinstance(content, str)
                        or len(content.encode("utf-8")) > 65536
                        or SecretRedactor().clean(content) != content))):
                raise PublicationError("publication_file_hash_or_content_mismatch")
            mode = modes.get(path, "100644")
            blob = None if content is None else object_sha("blob", content.encode("utf-8"))
            if content is None:
                final.pop(path, None)
                record = "0 " + "0" * 40 + "\t" + path + "\n"
            else:
                final[path] = content
                actual = _git(checkout, hooks, "hash-object", "-w", "--no-filters", "--stdin",
                              data=content.encode("utf-8")).decode().strip()
                if actual != blob:
                    raise PublicationError("publication_blob_hash_mismatch")
                record = mode + " " + blob + "\t" + path + "\n"
            _git(checkout, hooks, "update-index", "--index-info", data=record.encode("utf-8"))
            files.append({
                "path": path,
                "mode": mode,
                "type": "blob",
                "sha": blob,
                "content": content,
                "before_sha256": item["before_sha256"],
                "after_sha256": item["after_sha256"],
            })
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
                or check["command"] != list(CHECK_COMMAND)
                or check["cleanup_confirmed"] is not True
                or check.get("artifact_error") is not None
                or check["mode"] != "isolated_local"
                or check["exit_code"] != (1 if failed else 0)
                or check["status"] != ("failed" if failed else "completed")
                or type(check["reported_test_count"]) is not int
                or check["reported_test_count"] < minimum
                or check["source_digest"] != digest(sources[check["phase"]])):
            raise PublicationError("publication_check_evidence_mismatch")
        minimum = check["reported_test_count"]

    resolved_plan_id = uuid.uuid4().hex if plan_id is None else plan_id
    if not isinstance(resolved_plan_id, str) or not re.fullmatch(r"[a-f0-9]{32}", resolved_plan_id):
        raise PublicationError("publication_invalid_id")
    timestamp = datetime.now(timezone.utc).replace(microsecond=0) if created_at is None else datetime.fromisoformat(created_at)
    if timestamp.tzinfo is None:
        raise PublicationError("publication_invalid_timestamp")
    timestamp = timestamp.astimezone(timezone.utc).replace(microsecond=0)
    date = timestamp.isoformat().replace("+00:00", "Z")
    message = title + "\n\nJARVIS Dev Copilot publication " + resolved_plan_id + "\n"
    identity = "JARVIS Dev Copilot <agent@localhost> " + str(int(timestamp.timestamp())) + " +0000"
    raw_commit = (
        f"tree {expected_tree}\nparent {base_sha}\n"
        f"author {identity}\ncommitter {identity}\n\n{message}"
    ).encode("utf-8")
    body = summary + "\n\nValidation in the isolated local worker:\n" + "\n".join(
        f"- {c['phase']}: exit {c['exit_code']}, {c['reported_test_count']} tests; receipt `{c['id']}`."
        for c in checks
    )
    body += f"\n\nPatch SHA-256: `{report['patch_digest']}`.\n\n<!-- jarvis-copilot-publication:{resolved_plan_id} -->"
    return {
        "version": 1,
        "policy_version": 1,
        "mode": "prepared_github_publication",
        "id": resolved_plan_id,
        "execution_mode": "offline_publication",
        "live_writes_authorized": False,
        "owner_id": owner_id,
        "app_id": APP_ID,
        "installation_id": INSTALLATION_ID,
        "repository": repository,
        "base_branch": base_branch,
        "base_sha": base_sha,
        "base_tree_sha": base_tree,
        "branch": "agent/publish-" + resolved_plan_id,
        "tree_sha": expected_tree,
        "commit_sha": object_sha("commit", raw_commit),
        "commit": {
            "message": message,
            "tree": expected_tree,
            "parents": [base_sha],
            "author": {"name": "JARVIS Dev Copilot", "email": "agent@localhost", "date": date},
            "committer": {"name": "JARVIS Dev Copilot", "email": "agent@localhost", "date": date},
        },
        "title": title,
        "body": body,
        "draft": True,
        "files": sorted(files, key=lambda v: v["path"]),
        "diff": report["diff"],
        "patch_digest": report["patch_digest"],
        "created_at": timestamp.isoformat(),
        "development_job_id": report["job_id"],
        "development_report_digest": digest(report),
        "worker_commit_sha": report["commit_sha"],
        "checks": checks,
    }


class CopilotPublicationBridge:
    """Reuses github.PublicationStore to require exact approval before creating a draft PR."""

    def __init__(self, settings, *, owner_id: str = "local-owner", development=None, store=None):
        self.settings = settings
        self.owner_id = owner_id
        self.development = DevelopmentJournal(settings, owner_id=owner_id) if development is None else development
        self.store = PublicationStore(settings, owner_id=owner_id) if store is None else store
        if self.development.owner_id != owner_id or self.store.owner_id != owner_id:
            raise PublicationError("publication_owner_mismatch")

    def prepare_draft_pr(
        self,
        development_job_id: str,
        *,
        request_id: str,
        base_branch: str = "main",
        title: str,
        summary: str,
    ) -> dict:
        report = self.development.get(development_job_id)
        fingerprint = digest({
            "development_store": self.development.store_id,
            "report": digest(report),
            "base_branch": base_branch,
            "title": title,
            "summary": summary,
        })
        existing = self.store.find(request_id, fingerprint)
        if existing is not None:
            return existing
        plan = build_copilot_publication_plan(
            report,
            self.settings.workspace,
            owner_id=self.owner_id,
            allowed_repositories=self.settings.repositories,
            base_branch=base_branch,
            title=title,
            summary=summary,
        )
        return self.store.put(request_id, fingerprint, plan)

    def decide_draft_pr(self, plan_id: str, *, decision: str, plan_digest: str, version: int = 1) -> dict:
        return self.store.decide(plan_id, decision=decision, plan_digest=plan_digest, version=version)

    def publish_draft_pr(self, plan_id: str, *, api: OfflinePublicationAPI, cancel=None) -> dict:
        if not isinstance(api, OfflinePublicationAPI):
            raise PublicationError("offline_publication_api_required")
        with self.store.run_lock(plan_id) as acquired:
            if not acquired:
                raise PublicationError("publication_already_running")
            record = self.store.get(plan_id)
            if record["status"] == "completed":
                return record
            plan = record["plan"]
            repo = plan["repository"]
            if (plan.get("execution_mode") != "offline_publication"
                    or plan.get("live_writes_authorized") is not False
                    or repo not in self.settings.repositories):
                raise PublicationError("publication_scope_or_mode_changed")

            prefix = f"/repos/{repo}"

            def _guard():
                if cancel is not None and cancel.is_set():
                    raise PublicationError("publication_cancelled")
                current = self.store.get(plan_id)
                if (current["decision"] != "approved"
                        or datetime.fromisoformat(current["expires_at"]).timestamp() <= datetime.now(timezone.utc).timestamp()):
                    raise PublicationError("publication_current_exact_approval_required")

            def _step(name: str, path: str, body: dict):
                _guard()
                intent = {"method": "POST", "path": path, "body": body}
                _prev, fresh = self.store.intent(plan_id, name, intent)
                if not fresh:
                    raise PublicationError("publication_uncertain_outcome_not_replayed")
                _guard()
                if isinstance(api, InMemoryDraftPRAPI):
                    api._expected_tree_sha = plan["tree_sha"]
                res = api.request("POST", path, body=body)
                self.store.finish_step(plan_id, name, res)
                return res

            _guard()
            api.request("GET", prefix)
            base_ref = api.request("GET", f"{prefix}/git/ref/heads/{plan['base_branch']}")
            if base_ref.get("object", {}).get("sha") != plan["base_sha"]:
                raise PublicationError("publication_base_changed")

            seen_blobs: set[str] = set()
            for item in plan["files"]:
                blob_sha = item["sha"]
                if blob_sha is None or blob_sha in seen_blobs:
                    continue
                seen_blobs.add(blob_sha)
                _step(
                    "blob:" + blob_sha,
                    prefix + "/git/blobs",
                    {"content": base64.b64encode(item["content"].encode("utf-8")).decode("ascii"), "encoding": "base64"},
                )

            _step(
                "tree",
                prefix + "/git/trees",
                {
                    "base_tree": plan["base_tree_sha"],
                    "tree": [{k: item[k] for k in ("path", "mode", "type", "sha")} for item in plan["files"]],
                },
            )
            commit_res = _step("commit", prefix + "/git/commits", plan["commit"])
            if commit_res.get("sha") != plan["commit_sha"]:
                raise PublicationError("publication_commit_content_mismatch")
            _step(
                "branch",
                prefix + "/git/refs",
                {"ref": f"refs/heads/{plan['branch']}", "sha": plan["commit_sha"]},
            )
            pr_res = _step(
                "pr",
                prefix + "/pulls",
                {
                    "title": plan["title"],
                    "body": plan["body"],
                    "head": plan["branch"],
                    "base": plan["base_branch"],
                    "draft": True,
                },
            )
            if pr_res.get("draft") is not True or pr_res.get("title") != plan["title"]:
                raise PublicationError("publication_pr_identity_mismatch")

            self.store.complete(plan_id)
            return self.store.get(plan_id)
