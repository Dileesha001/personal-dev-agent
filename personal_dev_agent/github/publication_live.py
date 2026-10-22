"""Separate live-publication prototype; exact owner review, never a model tool.

The owner OS account is the authentication boundary until browser login exists.
Only create-tree, create-commit, create-ref and create-draft-PR are implemented.
"""
from datetime import datetime, timezone
import hashlib
import json
import re
import time
import uuid

from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.worker.docker import CHECK_COMMAND
from personal_dev_agent.worker.journal import DevelopmentJournal, _id
from .auth import GitHubError, OWNER, REPOSITORY, REPOSITORY_ID, WRITE_PERMISSIONS, validate_repository
from .reader import RepositoryReader, APP_ID, INSTALLATION_ID, PREFIX, file_path, sha


POLICY = "github-publication-v1"


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def object_sha(kind, data):
    return hashlib.sha1(kind.encode() + b" " + str(len(data)).encode() + b"\0" + data).hexdigest()


def branch(value, *, agent=False):
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_/-]{1,100}", value)
            or any(p in {"", ".", ".."} for p in value.split("/"))
            or (agent and not re.fullmatch(r"agent/[A-Za-z0-9_-]{1,80}", value))):
        raise GitHubError("github_invalid_publication_branch")
    return value


def expected_commit(plan):
    timestamp = int(datetime.fromisoformat(plan["date"].replace("Z", "+00:00")).timestamp())
    identity = f"Personal Dev Agent <agent@localhost> {timestamp} +0000"
    raw = (f"tree {plan['tree_sha']}\nparent {plan['base_sha']}\nauthor {identity}\n"
           f"committer {identity}\n\n{plan['message']}\n").encode()
    return object_sha("commit", raw)


class PublicationSession(RepositoryReader):
    """Separate explicit profile: ordinary RepositoryReader still requires reads only."""
    permissions = WRITE_PERMISSIONS

    def post(self, suffix, body):
        self._guard()
        if self._token is None or suffix not in {"/git/trees", "/git/commits", "/git/refs", "/pulls"}:
            raise GitHubError("github_invalid_publication_operation")
        self._requests += 1
        return self.api.request("POST", PREFIX + suffix, self._token, body)


class PublicationService:
    def __init__(self, settings, *, owner_id="local-owner"):
        self.journal = DevelopmentJournal(settings, owner_id=owner_id)
        self.owner_id = owner_id
        with self.journal._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS github_publications("
                       "id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, job_id TEXT NOT NULL, "
                       "plan TEXT NOT NULL, digest TEXT NOT NULL, decision TEXT NOT NULL, "
                       "expires REAL NOT NULL, steps TEXT NOT NULL, "
                       "UNIQUE(owner_id,job_id))")
            db.execute("CREATE TABLE IF NOT EXISTS github_publication_events("
                       "sequence INTEGER PRIMARY KEY, publication_id TEXT NOT NULL, "
                       "kind TEXT NOT NULL, digest TEXT NOT NULL, created REAL NOT NULL)")

    @staticmethod
    def _event(db, publication_id, kind, plan_digest):
        db.execute("INSERT INTO github_publication_events(publication_id,kind,digest,created) VALUES(?,?,?,?)",
                   (publication_id, kind, plan_digest, time.time()))

    def _row(self, db, publication_id):
        row = db.execute("SELECT * FROM github_publications WHERE id=? AND owner_id=?",
                         (_id(publication_id), self.owner_id)).fetchone()
        if row is None:
            raise GitHubError("github_publication_not_found")
        if digest(json.loads(row["plan"])) != row["digest"]:
            raise GitHubError("github_publication_plan_binding_invalid")
        return dict(row)

    def review(self, publication_id):
        with self.journal._db() as db:
            row = self._row(db, publication_id)
            events = [dict(event) for event in db.execute(
                "SELECT kind,digest,created FROM github_publication_events WHERE publication_id=? ORDER BY sequence",
                (publication_id,))]
        row["plan"] = json.loads(row["plan"])
        row["steps"] = json.loads(row["steps"])
        row["expired"] = time.time() >= row["expires"]
        row["events"] = events
        return row

    def decide(self, publication_id, decision, plan_digest):
        if decision not in {"approved", "rejected", "revoked"}:
            raise GitHubError("github_invalid_publication_decision")
        with self.journal._db() as db:
            row = self._row(db, publication_id)
            if (row["digest"] != plan_digest or (decision != "revoked" and
                    (row["decision"] != "pending" or time.time() >= row["expires"]))):
                raise GitHubError("github_publication_decision_stale")
            if decision == "revoked" and row["decision"] not in {"pending", "approved"}:
                raise GitHubError("github_publication_decision_stale")
            db.execute("UPDATE github_publications SET decision=? WHERE id=?", (decision, publication_id))
            self._event(db, publication_id, decision, row["digest"])
        return self.review(publication_id)

    def renew(self, publication_id):
        """Explicit owner request for a new review round; never grants approval."""
        with self.journal.run_lock(publication_id) as acquired:
            if not acquired:
                raise GitHubError("github_publication_busy")
            with self.journal._db() as db:
                row = self._row(db, publication_id)
                plan = json.loads(row["plan"])
                plan.update(approval_round=plan["approval_round"] + 1, issued=time.time())
                plan["expires"] = plan["issued"] + 900
                db.execute("UPDATE github_publications SET plan=?,digest=?,decision='pending',expires=? WHERE id=?",
                           (canonical(plan), digest(plan), plan["expires"], publication_id))
                self._event(db, publication_id, "review_renewed", digest(plan))
        return self.review(publication_id)

    @staticmethod
    def _report(report):
        if (report.get("status") != "completed" or report.get("mode") != "isolated_local"
                or report.get("repository") not in {REPOSITORY, REPOSITORY.lower()}
                or report.get("checkout_cleaned") is not True
                or report.get("cancel_requested") or report.get("source_untouched") is not True
                or report.get("publication") != "not_published"
                or report.get("patch_digest") != hashlib.sha256(report.get("diff", "").encode()).hexdigest()):
            raise GitHubError("github_worker_result_not_publishable")
        sha(report.get("base_sha"))
        sha(report.get("tree_sha"))
        checks = report.get("checks", [])
        if [c.get("phase") for c in checks] not in (["baseline", "final"], ["baseline", "regression", "final"]):
            raise GitHubError("github_worker_checks_invalid")
        count = 1
        for check in checks:
            regression = check["phase"] == "regression"
            if (check.get("id") != digest({k: v for k, v in check.items() if k != "id"})
                    or check.get("mode") != "isolated_local" or check.get("command") != list(CHECK_COMMAND)
                    or check.get("cleanup_confirmed") is not True or check.get("artifact_error") is not None
                    or check.get("exit_code") != (1 if regression else 0)
                    or check.get("status") != ("failed" if regression else "completed")
                    or type(check.get("reported_test_count")) is not int or check["reported_test_count"] < count
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", check.get("image_id", ""))):
                raise GitHubError("github_worker_checks_invalid")
            count = check["reported_test_count"]
        changes = report.get("changed_files", [])
        if not 1 <= len(changes) <= 100:
            raise GitHubError("github_worker_changes_invalid")
        paths = set()
        for change in changes:
            path, content = change.get("path"), change.get("content")
            file_path(path)
            if (path.casefold().startswith(".github/") or path.casefold() in paths
                    or path not in report.get("write_paths", [])
                    or change.get("change") not in {"added", "modified"}
                    or not isinstance(content, str) or len(content.encode()) > 16384 or "\0" in content
                    or change.get("after_sha256") != hashlib.sha256(content.encode()).hexdigest()):
                raise GitHubError("github_worker_changes_invalid")
            paths.add(path.casefold())
        if SecretRedactor().clean(report) != report:
            raise GitHubError("github_sensitive_publication_refused")

    def prepare(self, job_id, reader, *, base_branch, head_branch, title, body, message):
        """Read the owner-scoped durable job, never accept caller-supplied worker evidence."""
        report = self.journal.get(job_id)
        self._report(report)
        branch(base_branch)
        branch(head_branch, agent=True)
        if base_branch == head_branch:
            raise GitHubError("github_invalid_publication_branch")
        for value, limit in ((title, 200), (body, 16384), (message, 200)):
            if (not isinstance(value, str) or not value.strip() or len(value.encode()) > limit
                    or "\r" in value or "\0" in value or SecretRedactor().clean(value) != value):
                raise GitHubError("github_invalid_publication_text")
        if "\n" in title or "\n" in message:
            raise GitHubError("github_invalid_publication_text")
        self._base(reader, base_branch, report["base_sha"])
        if self._ref(reader, head_branch) is not None or self._prs(reader, head_branch):
            raise GitHubError("github_publication_branch_collision")
        commit = reader._get(PREFIX + "/git/commits/" + report["base_sha"])
        base_tree = sha(commit.get("tree", {}).get("sha"))
        tree = reader._get(PREFIX + "/git/trees/" + base_tree + "?recursive=1")
        if tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
            raise GitHubError("github_incomplete_tree")
        entries = {v["path"]: v for v in tree["tree"]}
        edits = []
        for change in report["changed_files"]:
            path = change["path"]
            for index in range(1, len(path.split("/"))):
                parent = entries.get("/".join(path.split("/")[:index]))
                if parent is not None and (parent.get("mode") != "040000" or parent.get("type") != "tree"):
                    raise GitHubError("github_link_or_submodule_refused")
            previous = entries.get(path)
            if previous is None:
                if change["change"] != "added" or change.get("before_sha256") is not None:
                    raise GitHubError("github_worker_base_mismatch")
                mode = "100644"
            else:
                content = reader.read_file(path, report["base_sha"])["data"]
                if content["sha256"] != change.get("before_sha256") or change["change"] != "modified":
                    raise GitHubError("github_worker_base_mismatch")
                mode = previous["mode"]
            edits.append({"path": path, "mode": mode, "type": "blob", "content": change["content"]})
        publication_id = uuid.uuid4().hex
        marker = f"<!-- personal-dev-agent-publication:{publication_id} -->"
        evidence = "\n\nValidation (isolated local worker):\n" + "\n".join(
            f"- {c['phase']}: exit {c['exit_code']}, {c['reported_test_count']} tests; receipt `{c['id']}`"
            for c in report["checks"])
        issued = time.time()
        plan = {"version": 1, "policy": POLICY, "mode": "github_live_publication",
                "approval_round": 1, "issued": issued, "expires": issued + 900,
                "owner_id": self.owner_id, "job_id": job_id, "publication_id": publication_id,
                "app_id": APP_ID, "installation_id": INSTALLATION_ID, "repository": REPOSITORY,
                "repository_id": REPOSITORY_ID, "permissions": WRITE_PERMISSIONS,
                "worker_digest": digest(report), "base_branch": base_branch, "base_sha": report["base_sha"],
                "base_tree": base_tree, "head_branch": head_branch, "tree_sha": report["tree_sha"],
                "edits": edits, "diff": report["diff"], "patch_digest": report["patch_digest"],
                "checks": report["checks"], "message": message,
                "date": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                "title": title, "body": body + evidence + "\n\n" + marker, "draft": True}
        plan["commit_sha"] = expected_commit(plan)
        if len(canonical(plan).encode()) > 524288:
            raise GitHubError("github_publication_plan_too_large")
        with self.journal._db() as db:
            old = db.execute("SELECT id FROM github_publications WHERE owner_id=? AND job_id=?",
                             (self.owner_id, job_id)).fetchone()
            if old is not None:
                raise GitHubError("github_job_already_has_publication")
            db.execute("INSERT INTO github_publications VALUES(?,?,?,?,?,?,?,?)",
                       (publication_id, self.owner_id, job_id, canonical(plan), digest(plan), "pending",
                        plan["expires"], "{}"))
            self._event(db, publication_id, "review_issued", digest(plan))
        return self.review(publication_id)

    @staticmethod
    def _ref(reader, name):
        try:
            value = reader._get(PREFIX + "/git/ref/heads/" + name)
        except GitHubError as error:
            if str(error) == "github_resource_missing_or_private":
                return None
            raise
        if value.get("ref") != "refs/heads/" + name or value.get("object", {}).get("type") != "commit":
            raise GitHubError("github_invalid_publication_ref")
        return sha(value["object"].get("sha"))

    @classmethod
    def _base(cls, reader, name, revision):
        repository = reader._identity()
        if repository.get("archived") is True or repository.get("disabled") is True:
            raise GitHubError("github_repository_not_writable")
        if cls._ref(reader, name) != revision:
            raise GitHubError("github_publication_base_changed")

    @staticmethod
    def _prs(reader, head):
        # Fixed queries, bounded pagination; never follow returned URLs.
        return reader._pages("/pulls?state=all&head=" + OWNER + ":" + head)

    def _gate(self, publication_id):
        review = self.review(publication_id)
        plan = review["plan"]
        if (review["decision"] != "approved" or review["expired"] or plan["policy"] != POLICY
                or plan["mode"] != "github_live_publication" or plan["owner_id"] != self.owner_id
                or plan["repository"] != REPOSITORY or plan["repository_id"] != REPOSITORY_ID
                or plan["app_id"] != APP_ID or plan["installation_id"] != INSTALLATION_ID
                or plan["permissions"] != WRITE_PERMISSIONS or plan["draft"] is not True
                or review["expires"] != plan["expires"]
                or expected_commit(plan) != plan["commit_sha"]):
            raise GitHubError("github_publication_approval_required_or_stale")
        report = self.journal.get(plan["job_id"])
        self._report(report)
        if digest(report) != plan["worker_digest"]:
            raise GitHubError("github_publication_worker_changed")
        edits = [{"path": c["path"], "mode": e["mode"], "type": "blob", "content": c["content"]}
                 for c, e in zip(report["changed_files"], plan["edits"])]
        if (len(plan["edits"]) != len(report["changed_files"]) or edits != plan["edits"]
                or any(e["mode"] not in {"100644", "100755"} for e in plan["edits"])
                or plan["diff"] != report["diff"] or plan["patch_digest"] != report["patch_digest"]
                or plan["tree_sha"] != report["tree_sha"] or plan["base_sha"] != report["base_sha"]
                or plan["checks"] != report["checks"]):
            raise GitHubError("github_publication_diff_binding_invalid")
        return review

    def _prewrite(self, publication_id, session, plan, plan_digest, step):
        """Last bounded reads before dispatch; no remote mutation in this gate."""
        self._base(session, plan["base_branch"], plan["base_sha"])
        head = self._ref(session, plan["head_branch"])
        if step == "pull_request":
            if head != plan["commit_sha"]:
                raise GitHubError("github_publication_head_changed")
        elif head is not None:
            raise GitHubError("github_publication_branch_collision")
        if self._prs(session, plan["head_branch"]):
            raise GitHubError("github_publication_pr_collision")
        if self._gate(publication_id)["digest"] != plan_digest:
            raise GitHubError("github_publication_decision_stale")
        session._guard()

    def _record(self, publication_id, step, value):
        with self.journal._db() as db:
            row = self._row(db, publication_id)
            steps = json.loads(row["steps"])
            steps[step] = value
            db.execute("UPDATE github_publications SET steps=? WHERE id=?", (canonical(steps), publication_id))
            self._event(db, publication_id, step + ":" + value["state"], row["digest"])

    def execute(self, publication_id, credential, *, api=None, cancel=None):
        # OS lock is released on process death. Each dispatch intent is separately
        # committed before the network request, so a restart can only reconcile it.
        with self.journal.run_lock(publication_id) as acquired:
            if not acquired:
                raise GitHubError("github_publication_busy")
            review = self._gate(publication_id)
            plan = review["plan"]
            with PublicationSession(credential, api=api, cancel=cancel) as session:
                for step in ("tree", "commit", "branch", "pull_request"):
                    review = self._gate(publication_id)
                    self._base(session, plan["base_branch"], plan["base_sha"])
                    state = review["steps"].get(step)
                    current_head = self._ref(session, plan["head_branch"])
                    if (current_head is not None and current_head != plan["commit_sha"]) or (
                            current_head is not None and "branch" not in review["steps"]):
                        raise GitHubError("github_publication_branch_collision")
                    if step == "pull_request" and current_head != plan["commit_sha"]:
                        raise GitHubError("github_publication_head_changed")
                    if state is not None:
                        # Revalidate even stored successes. Never replay an intent.
                        result = self._reconcile(session, plan, step)
                        self._record(publication_id, step, {"state": "succeeded", "result": result})
                        continue
                    if step == "branch" and current_head is not None:
                        raise GitHubError("github_publication_branch_collision")
                    if step == "pull_request" and self._prs(session, plan["head_branch"]):
                        raise GitHubError("github_publication_pr_collision")
                    # Check approval/cancellation again after all preflight reads.
                    self._gate(publication_id)
                    session._guard()
                    self._record(publication_id, step, {"state": "uncertain"})
                    suffix, body = self._request(plan, step)
                    self._prewrite(publication_id, session, plan, review["digest"], step)
                    returned = session.post(suffix, body)
                    # Retain safe identifiers before follow-up reads can fail.
                    if step == "pull_request" and isinstance(returned, dict):
                        number = returned.get("number")
                        RepositoryReader._number(number)
                        url = f"https://github.com/{REPOSITORY}/pull/{number}"
                        if returned.get("html_url") == url:
                            self._record(publication_id, step, {"state": "uncertain", "returned":
                                {"number": number, "url": url, "draft": returned.get("draft") is True}})
                    if step in {"tree", "commit"} and isinstance(returned, dict):
                        if returned.get("sha") != plan["tree_sha" if step == "tree" else "commit_sha"]:
                            raise GitHubError("github_publication_object_mismatch")
                    result = self._reconcile(session, plan, step)
                    self._record(publication_id, step, {"state": "succeeded", "result": result})
            return self.review(publication_id)

    @staticmethod
    def _request(plan, step):
        if step == "tree":
            return "/git/trees", {"base_tree": plan["base_tree"], "tree": plan["edits"]}
        if step == "commit":
            identity = {"name": "Personal Dev Agent", "email": "agent@localhost", "date": plan["date"]}
            return "/git/commits", {"message": plan["message"] + "\n", "tree": plan["tree_sha"],
                                    "parents": [plan["base_sha"]], "author": identity, "committer": identity}
        if step == "branch":
            return "/git/refs", {"ref": "refs/heads/" + plan["head_branch"], "sha": plan["commit_sha"]}
        if step != "pull_request":
            raise GitHubError("github_invalid_publication_operation")
        return "/pulls", {"title": plan["title"], "body": plan["body"], "base": plan["base_branch"],
                           "head": plan["head_branch"], "draft": True, "maintainer_can_modify": False}

    def _reconcile(self, session, plan, step):
        if step in {"tree", "commit"}:
            revision = plan["tree_sha" if step == "tree" else "commit_sha"]
            value = session._get(PREFIX + "/git/" + ("trees/" if step == "tree" else "commits/") + revision)
            if value.get("sha") != revision:
                raise GitHubError("github_publication_object_mismatch")
            if step == "tree" and value.get("truncated") is not False:
                raise GitHubError("github_incomplete_tree")
            if step == "commit" and (value.get("tree", {}).get("sha") != plan["tree_sha"]
                    or [p.get("sha") for p in value.get("parents", [])] != [plan["base_sha"]]
                    or value.get("message", "").rstrip("\n") != plan["message"]):
                raise GitHubError("github_publication_object_mismatch")
            return {"sha": revision}
        if step == "branch":
            if self._ref(session, plan["head_branch"]) != plan["commit_sha"]:
                raise GitHubError("github_publication_reconciliation_required")
            return {"ref": "refs/heads/" + plan["head_branch"], "sha": plan["commit_sha"],
                    "url": "https://github.com/" + REPOSITORY + "/tree/" + plan["head_branch"]}
        values = self._prs(session, plan["head_branch"])
        if len(values) != 1:
            raise GitHubError("github_publication_reconciliation_required")
        value = values[0]
        number = value.get("number")
        RepositoryReader._number(number)
        # A filtered list alone is insufficient evidence of repository/head identity.
        value = session._get(PREFIX + "/pulls/" + str(number))
        for side in ("base", "head"):
            validate_repository(value.get(side, {}).get("repo"))
        url = f"https://github.com/{REPOSITORY}/pull/{number}"
        if (value.get("number") != number or value.get("draft") is not True or value.get("state") != "open"
                or value.get("html_url") != url or value.get("title") != plan["title"]
                or value.get("body") != plan["body"] or value["base"].get("ref") != plan["base_branch"]
                or value["base"].get("sha") != plan["base_sha"]
                or value["head"].get("ref") != plan["head_branch"]
                or value["head"].get("sha") != plan["commit_sha"]):
            raise GitHubError("github_publication_pr_mismatch")
        return {"number": number, "url": url, "head_sha": plan["commit_sha"], "draft": True}
