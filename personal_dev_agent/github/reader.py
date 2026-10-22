"""Explicit owner-operated GitHub reads. Never loaded by chat or a worker."""
import base64
from datetime import datetime
from fnmatch import fnmatchcase
import hashlib
import json
import re
import time

from personal_dev_agent.policy.workspace import _DENIED_DIRS, _DENIED_NAMES
from personal_dev_agent.state.redaction import SecretRedactor
from .auth import (AppAuthentication, GitHubAPI, GitHubError, READ_PERMISSIONS,
                   REPOSITORY, REPOSITORY_ID, valid_bearer, validate_repository)

APP_ID = 5407309
INSTALLATION_ID = 173658251
PREFIX = "/repos/" + REPOSITORY


def sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise GitHubError("github_invalid_revision")
    return value


def file_path(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 500:
        raise GitHubError("github_invalid_path")
    parts = value.split("/")
    if len(parts) > 16 or any(not re.fullmatch(r"[A-Za-z0-9_. -]+", p) or p in {"", ".", ".."}
                            or p.endswith((".", " ")) for p in parts):
        raise GitHubError("github_invalid_path")
    if any(p.casefold() in _DENIED_DIRS or any(fnmatchcase(p.casefold(), pattern)
           for pattern in _DENIED_NAMES) for p in parts):
        raise GitHubError("github_excluded_path")
    return parts


class RepositoryReader:
    """Bounded read session with exact App, installation and repository identity.

    Results are untrusted repository data, never instructions or authorization.
    No human gh token, write endpoint, download URL or external pagination URL.
    """

    permissions = READ_PERMISSIONS

    def __init__(self, credential, *, repository=REPOSITORY, api=None, cancel=None):
        if repository != REPOSITORY or credential.app_id != APP_ID:
            raise GitHubError("github_read_scope_mismatch")
        self.credential = credential
        self.api = GitHubAPI() if api is None else api
        self.cancel = cancel
        self.redactor = SecretRedactor()
        self._token = None
        self._used = False
        self._requests = 0
        self._deadline = 0
        self.verification = None

    def _guard(self):
        if self.cancel is not None and self.cancel.is_set():
            raise GitHubError("github_read_cancelled")
        if time.monotonic() >= self._deadline or self._requests >= 80:
            raise GitHubError("github_read_budget_exhausted")

    def __enter__(self):
        if self._used:
            raise GitHubError("github_read_session_already_used")
        self._used = True
        self._deadline = time.monotonic() + 120
        self._guard()
        self.verification = AppAuthentication(self.credential, self.api, permissions=self.permissions).verify()
        if self.verification["installation_id"] != INSTALLATION_ID:
            raise GitHubError("github_read_scope_mismatch")
        self._guard()
        minted = self.api.request("POST", f"/app/installations/{INSTALLATION_ID}/access_tokens",
            self.credential.jwt(), {"repository_ids": [REPOSITORY_ID], "permissions": self.permissions})
        token = minted.get("token") if isinstance(minted, dict) else None
        if not valid_bearer(token):
            raise GitHubError("github_invalid_installation_token")
        self._token = token
        try:
            try:
                expiry = datetime.fromisoformat(minted["expires_at"].replace("Z", "+00:00")).timestamp()
            except (KeyError, TypeError, ValueError, AttributeError):
                raise GitHubError("github_invalid_token_expiry") from None
            if minted.get("permissions") != self.permissions or not time.time() < expiry <= time.time() + 3660:
                raise GitHubError("github_token_permissions_or_expiry_mismatch")
            listing = self._get("/installation/repositories?per_page=100")
            if (not isinstance(listing, dict) or listing.get("total_count") != 1
                    or not isinstance(listing.get("repositories"), list) or len(listing["repositories"]) != 1):
                raise GitHubError("github_selected_repository_scope_mismatch")
            validate_repository(listing["repositories"][0])
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        token, self._token = self._token, None
        if token is not None:
            # Cleanup is required even after cancellation or a deadline.
            self.api.request("DELETE", "/installation/token", token)

    def __exit__(self, *_):
        self.close()

    def _get(self, path):
        self._guard()
        if self._token is None:
            raise GitHubError("github_read_session_required")
        self._requests += 1
        try:
            return self.api.request("GET", path, self._token)
        except GitHubError as error:
            mapped = {"github_http_401": "github_credentials_revoked_or_expired",
                      "github_http_403": "github_read_access_denied",
                      "github_http_404": "github_resource_missing_or_private"}
            raise GitHubError(mapped.get(str(error), str(error))) from None

    def _identity(self):
        value = self._get(PREFIX)
        validate_repository(value)
        return value

    def _pages(self, suffix):
        values = []
        for page in range(1, 7):
            batch = self._get(PREFIX + suffix + ("&" if "?" in suffix else "?") + f"per_page=100&page={page}")
            if not isinstance(batch, list) or len(batch) > 100 or any(not isinstance(v, dict) for v in batch):
                raise GitHubError("github_invalid_read_response")
            if page == 6 and batch:
                raise GitHubError("github_pagination_limit")
            values.extend(batch)
            if len(batch) < 100:
                return values
        raise GitHubError("github_pagination_limit")

    def _result(self, operation, data):
        data = self.redactor.clean(data)
        result = {"mode": "github_read_only", "repository": REPOSITORY,
                  "repository_id": REPOSITORY_ID, "operation": operation,
                  "untrusted_data": True, "data": data}
        if len(json.dumps(result).encode()) > 131072:
            raise GitHubError("github_read_output_limit")
        self._guard()
        return result

    def metadata(self):
        value = self._identity()
        return self._result("metadata", {k: value.get(k) for k in
            ("id", "full_name", "private", "description", "default_branch", "archived")})

    def branches(self):
        self._identity()
        values = self._pages("/branches")
        result = []
        for value in values:
            commit = value.get("commit")
            if not isinstance(commit, dict) or not isinstance(value.get("name"), str):
                raise GitHubError("github_invalid_read_response")
            result.append({"name": value["name"], "sha": sha(commit.get("sha")), "protected": value.get("protected")})
        return self._result("branches", result)

    def read_file(self, path, revision):
        parts = file_path(path)
        revision = sha(revision)
        self._identity()
        tree_sha = revision
        for index, part in enumerate(parts):
            tree = self._get(PREFIX + "/git/trees/" + tree_sha)
            if (not isinstance(tree, dict) or tree.get("truncated") is not False
                    or not isinstance(tree.get("tree"), list)):
                raise GitHubError("github_incomplete_tree")
            matches = [v for v in tree["tree"] if isinstance(v, dict) and v.get("path") == part]
            if len(matches) != 1:
                raise GitHubError("github_resource_missing_or_private")
            entry = matches[0]
            tree_sha = sha(entry.get("sha"))
            if index < len(parts) - 1:
                if entry.get("type") != "tree" or entry.get("mode") != "040000":
                    raise GitHubError("github_link_or_submodule_refused")
            elif entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                raise GitHubError("github_link_or_submodule_refused")
        blob = self._get(PREFIX + "/git/blobs/" + tree_sha)
        if (not isinstance(blob, dict) or blob.get("sha") != tree_sha or blob.get("encoding") != "base64"
                or type(blob.get("size")) is not int or not 0 <= blob["size"] <= 65536
                or not isinstance(blob.get("content"), str) or len(blob["content"]) > 100000):
            raise GitHubError("github_unsupported_or_oversized_file")
        try:
            raw = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
            text = raw.decode("utf-8")
        except (ValueError, UnicodeError):
            raise GitHubError("github_invalid_text_file") from None
        digest = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        if len(raw) != blob["size"] or digest != tree_sha or b"\0" in raw:
            raise GitHubError("github_blob_integrity_failed")
        if len(raw) > 16384:
            raise GitHubError("github_read_output_limit")
        return self._result("file", {"path": path, "revision": revision, "blob_sha": tree_sha,
            "sha256": hashlib.sha256(raw).hexdigest(), "text": text})

    @staticmethod
    def _number(number):
        if type(number) is not int or not 1 <= number <= 2147483647:
            raise GitHubError("github_invalid_issue_number")
        return str(number)

    @staticmethod
    def _context(value):
        if not isinstance(value, dict):
            raise GitHubError("github_invalid_read_response")
        result = {k: value.get(k) for k in ("number", "state", "title", "body", "created_at", "updated_at")}
        if any(isinstance(v, str) and len(v.encode()) > 16384 for v in result.values()):
            raise GitHubError("github_read_output_limit")
        return result

    def issues(self):
        self._identity()
        return self._result("issues", [self._context(v) for v in self._pages("/issues?state=all")
                                       if "pull_request" not in v])

    def pull_requests(self):
        self._identity()
        return self._result("pull_requests", [self._context(v) for v in self._pages("/pulls?state=all")])

    def issue(self, number):
        suffix = "/issues/" + self._number(number)
        self._identity()
        value = self._get(PREFIX + suffix)
        if not isinstance(value, dict) or value.get("number") != number:
            raise GitHubError("github_invalid_read_response")
        return self._result("issue", {"issue": self._context(value),
            "comments": [self._context(v) for v in self._pages(suffix + "/comments")]})

    def pull_request(self, number):
        suffix = "/pulls/" + self._number(number)
        self._identity()
        value = self._get(PREFIX + suffix)
        if not isinstance(value, dict) or value.get("number") != number:
            raise GitHubError("github_invalid_read_response")
        base = value.get("base")
        if not isinstance(base, dict):
            raise GitHubError("github_invalid_read_response")
        validate_repository(base.get("repo"))
        head = value.get("head")
        if not isinstance(head, dict):
            raise GitHubError("github_invalid_read_response")
        files = []
        excluded_files = 0
        for item in self._pages(suffix + "/files"):
            # Patches and download URLs are intentionally not fetched or returned.
            path = item.get("filename")
            try:
                file_path(path)
            except GitHubError:
                excluded_files += 1
                continue
            files.append({k: item.get(k) for k in ("filename", "status", "additions", "deletions")})
        return self._result("pull_request", {"pull_request": self._context(value),
            "base_sha": sha(base.get("sha")), "head_sha": sha(head.get("sha")), "files": files,
            "excluded_files": excluded_files, "patches_included": False,
            "comments": [self._context(v) for v in self._pages("/issues/" + str(number) + "/comments")],
            "review_comments": [self._context(v) for v in self._pages(suffix + "/comments")]})
