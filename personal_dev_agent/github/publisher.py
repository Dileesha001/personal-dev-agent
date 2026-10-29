"""T17 publication operations with offline dispatch; T18 gates live activation."""
import base64
from datetime import datetime
import time

from personal_dev_agent.worker.journal import DevelopmentJournal
from .auth import GitHubError, REPOSITORY, validate_repository
from .reader import PREFIX
from .publication_plan import PublicationError, build_plan, canonical, digest
from .publication_store import PublicationStore


class OfflinePublicationAPI:
    """Trusted test double interface. Implementations must have no network effects.

    This interface is deliberately not a GitHubAPI subclass and contains no
    credential loading. The product CLI has no option to inject an API.
    """
    def request(self, method, path, *, body=None):
        raise NotImplementedError


class PublicationService:
    def __init__(self, settings, *, owner_id="local-owner", development=None, store=None):
        self.settings, self.owner_id = settings, owner_id
        self.development = DevelopmentJournal(settings, owner_id=owner_id) if development is None else development
        self.store = PublicationStore(settings, owner_id=owner_id) if store is None else store
        if self.development.owner_id != owner_id or self.store.owner_id != owner_id:
            raise PublicationError("publication_owner_mismatch")

    def prepare(self, development_job_id, *, request_id, base_branch, title, summary):
        if REPOSITORY not in self.settings.repositories:
            raise PublicationError("publication_repository_not_configured")
        report = self.development.get(development_job_id)
        fingerprint = digest({"development_store": self.development.store_id,
            "report": digest(report), "base_branch": base_branch, "title": title, "summary": summary})
        existing = self.store.find(request_id, fingerprint)
        if existing is not None:
            return existing
        plan = build_plan(report, self.settings.workspace, owner_id=self.owner_id,
                          base_branch=base_branch, title=title, summary=summary)
        return self.store.put(request_id, fingerprint, plan)

    def publish(self, plan_id, *, api=None, cancel=None):
        # No flag, approval, environment variable, JSON field or human gh login
        # can turn this implementation-stage interface into a live writer.
        if not isinstance(api, OfflinePublicationAPI):
            raise PublicationError("github_live_publication_requires_t18")
        with self.store.run_lock(plan_id) as acquired:
            if not acquired:
                raise PublicationError("publication_already_running")
            record = self.store.get(plan_id)
            if record["status"] == "completed":
                return record
            plan = record["plan"]
            if (plan.get("execution_mode") != "offline_publication" or plan.get("live_writes_authorized") is not False
                    or plan["repository"] != REPOSITORY or REPOSITORY not in self.settings.repositories):
                raise PublicationError("publication_scope_or_mode_changed")
            engine = _PublicationOperations(self.store, plan, api, cancel=cancel)
            try:
                engine.run()
            except (KeyError, TypeError, AttributeError, IndexError, UnicodeError):
                raise PublicationError("publication_invalid_response") from None
            self.store.complete(plan_id)
            return self.store.get(plan_id)


class _PublicationOperations:
    def __init__(self, store, plan, api, *, cancel):
        self.store, self.plan, self.api, self.cancel = store, plan, api, cancel
        self.deadline, self.requests = time.monotonic() + 120, 0

    def _guard(self):
        if self.cancel is not None and self.cancel.is_set():
            raise PublicationError("publication_cancelled")
        if time.monotonic() >= self.deadline or self.requests >= 200:
            raise PublicationError("publication_execution_limit")
        record = self.store.get(self.plan["id"])
        if record["decision"] != "approved" or datetime.fromisoformat(record["expires_at"]).timestamp() <= time.time():
            raise PublicationError("publication_current_exact_approval_required")

    def _request(self, method, path, body=None):
        self._guard()
        self.requests += 1
        return self.api.request(method, path, body=body)

    def _maybe(self, path):
        try:
            return self._request("GET", path)
        except GitHubError as error:
            if str(error) != "github_http_404":
                raise
            return None

    def _step(self, name, path, body, read, validate):
        intent = {"method": "POST", "path": path, "body": body, "expected_read": read}
        previous, fresh = self.store.intent(self.plan["id"], name, intent)
        if not fresh:
            # Includes crash-after-send, lost response, and saved-receipt failure.
            value = self._maybe(read) if name != "pr" else self._find_pr()
            if value is None:
                raise PublicationError("publication_uncertain_outcome_not_replayed")
            receipt = validate(value)
        else:
            self._guard()
            value = self._request("POST", path, body)
            receipt = validate(value)
        self.store.finish_step(self.plan["id"], name, receipt)
        return receipt

    def _object(self, value, expected, kind):
        if not isinstance(value, dict) or value.get("sha") != expected:
            raise PublicationError("publication_" + kind + "_identity_mismatch")
        return {"kind": kind, "sha": expected, "mode": "simulation"}

    def _commit(self, value):
        receipt = self._object(value, self.plan["commit_sha"], "commit")
        expected = self.plan["commit"]
        if (value.get("tree", {}).get("sha") != expected["tree"]
                or [v.get("sha") for v in value.get("parents", [])] != expected["parents"]
                or value.get("message") != expected["message"]):
            raise PublicationError("publication_commit_content_mismatch")
        for role in ("author", "committer"):
            actual = value.get(role)
            if not isinstance(actual, dict) or any(actual.get(k) != expected[role][k] for k in ("name", "email")):
                raise PublicationError("publication_commit_content_mismatch")
            try:
                same_date = datetime.fromisoformat(actual["date"].replace("Z", "+00:00")) == datetime.fromisoformat(
                    expected[role]["date"].replace("Z", "+00:00"))
            except (KeyError, ValueError, TypeError, AttributeError):
                same_date = False
            if not same_date:
                raise PublicationError("publication_commit_content_mismatch")
        return receipt

    def _branch(self, value):
        if (not isinstance(value, dict) or value.get("ref") != "refs/heads/" + self.plan["branch"]
                or value.get("object", {}).get("sha") != self.plan["commit_sha"]
                or value.get("object", {}).get("type") != "commit"):
            raise PublicationError("publication_branch_conflict")
        return {"kind": "branch", "branch": self.plan["branch"], "sha": self.plan["commit_sha"],
                "url": "https://github.com/" + REPOSITORY + "/tree/" + self.plan["branch"], "mode": "simulation"}

    def _pr(self, value):
        if not isinstance(value, dict):
            raise PublicationError("publication_pr_identity_mismatch")
        head, base = value.get("head", {}), value.get("base", {})
        validate_repository(head.get("repo"))
        validate_repository(base.get("repo"))
        number = value.get("number")
        if (type(number) is not int or number <= 0 or type(value.get("id")) is not int or value["id"] <= 0
                or value.get("html_url") != "https://github.com/" + REPOSITORY + "/pull/" + str(number)
                or value.get("draft") is not True or value.get("state") != "open"
                or value.get("title") != self.plan["title"] or value.get("body") != self.plan["body"]
                or head.get("ref") != self.plan["branch"] or head.get("sha") != self.plan["commit_sha"]
                or base.get("ref") != self.plan["base_branch"] or base.get("sha") != self.plan["base_sha"]):
            raise PublicationError("publication_pr_identity_mismatch")
        return {"kind": "draft_pr", "id": value["id"], "number": number, "url": value["html_url"],
                "draft": True, "base_sha": base["sha"], "head_sha": head["sha"], "mode": "simulation"}

    def _find_pr(self):
        path = PREFIX + "/pulls?state=all&head=" + REPOSITORY.split("/")[0] + "%3A" + self.plan["branch"]
        path += "&base=" + self.plan["base_branch"] + "&per_page=100&page=1"
        values = self._request("GET", path)
        if not isinstance(values, list) or len(values) > 1:
            raise PublicationError("publication_ambiguous_pr_outcome")
        return values[0] if values else None

    def _preflight(self):
        validate_repository(self._request("GET", PREFIX))
        base = self._request("GET", PREFIX + "/git/ref/heads/" + self.plan["base_branch"])
        if (not isinstance(base, dict) or base.get("object", {}).get("sha") != self.plan["base_sha"]
                or base.get("object", {}).get("type") != "commit"):
            raise PublicationError("publication_base_changed")
        current = self._maybe(PREFIX + "/git/ref/heads/" + self.plan["branch"])
        steps = {s["name"] for s in self.store.get(self.plan["id"])["steps"]}
        if current is not None:
            if "branch" not in steps:
                raise PublicationError("publication_branch_already_exists")
            self._branch(current)
        if self._find_pr() is not None and "pr" not in steps:
            raise PublicationError("publication_pr_already_exists")

    def run(self):
        self._preflight()
        seen = set()
        for item in self.plan["files"]:
            expected = item["sha"]
            if expected is None or expected in seen:
                continue
            seen.add(expected)
            read = PREFIX + "/git/blobs/" + expected
            body = {"content": base64.b64encode(item["content"].encode()).decode(), "encoding": "base64"}
            self._step("blob:" + expected, PREFIX + "/git/blobs", body, read,
                       lambda value, expected=expected: self._object(value, expected, "blob"))
        body = {"base_tree": self.plan["base_tree_sha"], "tree": [
            {k: item[k] for k in ("path", "mode", "type", "sha")} for item in self.plan["files"]]}
        self._step("tree", PREFIX + "/git/trees", body, PREFIX + "/git/trees/" + self.plan["tree_sha"],
                   lambda value: self._object(value, self.plan["tree_sha"], "tree"))
        self._step("commit", PREFIX + "/git/commits", self.plan["commit"],
                   PREFIX + "/git/commits/" + self.plan["commit_sha"], self._commit)
        # Recheck base and collision state at the first remotely visible ref write.
        self._preflight()
        self._step("branch", PREFIX + "/git/refs", {"ref": "refs/heads/" + self.plan["branch"],
            "sha": self.plan["commit_sha"]}, PREFIX + "/git/ref/heads/" + self.plan["branch"], self._branch)
        self._preflight()
        self._step("pr", PREFIX + "/pulls", {"title": self.plan["title"], "body": self.plan["body"],
            "head": self.plan["branch"], "base": self.plan["base_branch"], "draft": True,
            "maintainer_can_modify": False}, "list_exact_head_and_base", self._pr)
