"""Read-only GitHub notifications & open-issues digest using a free fine-grained token."""
from collections.abc import Callable, Iterable
import json
import os
import re
import urllib.error
import urllib.request

from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.tools.web import MAX_WEB_BYTES, validate_public_https_url


_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}$", re.ASCII)
_GITHUB_HOSTS = frozenset({"api.github.com"})


class _GitHubNoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward bearer credentials across redirects.
        raise urllib.error.HTTPError(req.full_url, code, "Redirect blocked for authenticated GitHub request", headers, fp)


def _default_github_get(url: str, headers: dict[str, str], timeout: float, max_bytes: int) -> bytes:
    validate_public_https_url(url, allowed_hosts=_GITHUB_HOSTS, resolve_dns=True)
    opener = urllib.request.build_opener(_GitHubNoRedirectHandler())
    request = urllib.request.Request(url, headers=headers, method="GET")
    with opener.open(request, timeout=timeout) as response:
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("GitHub response exceeded maximum size")
    return data


def _sanitize_text(text: str, redactor: SecretRedactor, raw_token: str) -> str:
    cleaned = redactor.clean(str(text))
    if raw_token:
        cleaned = cleaned.replace(raw_token, "[REDACTED]")
    return cleaned


def fetch_github_digest(
    *,
    token: str | None = None,
    repositories: Iterable[str] = (),
    include_notifications: bool = True,
    max_items: int = 10,
    timeout: float = 10.0,
    http_get_fn: Callable[[str, dict[str, str], float, int], bytes] | None = None,
    redactor: SecretRedactor | None = None,
) -> dict:
    """Fetch read-only GitHub notifications & open issues without mutating state or leaking secrets."""
    raw_token = (os.environ.get("JARVIS_GITHUB_TOKEN", "") if token is None else str(token)).strip()
    cleaner = SecretRedactor() if redactor is None else redactor
    if not raw_token:
        return {
            "ok": False,
            "code": "token_missing",
            "untrusted_data": True,
            "notifications": [],
            "repositories": [],
            "total_items": 0,
            "summary_text": "GitHub digest skipped: set JARVIS_GITHUB_TOKEN with a read-only fine-grained token.",
        }
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw_token) or len(raw_token) > 512:
        return {
            "ok": False,
            "code": "invalid_token",
            "untrusted_data": True,
            "notifications": [],
            "repositories": [],
            "total_items": 0,
            "summary_text": "GitHub digest aborted: invalid token format.",
        }

    bounded = max(1, min(30, int(max_items)))
    valid_repos: list[str] = []
    for repo in repositories:
        candidate = str(repo).strip()
        if candidate and _REPO_RE.fullmatch(candidate) and candidate.split("/")[1] not in {".", ".."}:
            valid_repos.append(candidate)

    headers = {
        "Authorization": f"Bearer {raw_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "JARVIS-Local/1.0",
    }
    fetcher = _default_github_get if http_get_fn is None else http_get_fn

    def _get_json(url: str):
        validate_public_https_url(url, allowed_hosts=_GITHUB_HOSTS, resolve_dns=(http_get_fn is None))
        raw = fetcher(url, dict(headers), float(timeout), MAX_WEB_BYTES)
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_WEB_BYTES:
            raise ValueError("Invalid GitHub payload size")
        return json.loads(bytes(raw).decode("utf-8"))

    notifications: list[dict] = []
    repo_digests: list[dict] = []
    errors: list[str] = []

    if include_notifications:
        try:
            items = _get_json(f"https://api.github.com/notifications?all=false&per_page={bounded}")
            if isinstance(items, list):
                for item in items[:bounded]:
                    if not isinstance(item, dict):
                        continue
                    subject = item.get("subject") or {}
                    repo_obj = item.get("repository") or {}
                    notifications.append({
                        "repo": _sanitize_text(repo_obj.get("full_name", ""), cleaner, raw_token)[:140],
                        "title": _sanitize_text(subject.get("title", ""), cleaner, raw_token)[:200],
                        "kind": _sanitize_text(subject.get("type", ""), cleaner, raw_token)[:40],
                        "reason": _sanitize_text(item.get("reason", ""), cleaner, raw_token)[:40],
                        "updated_at": _sanitize_text(item.get("updated_at", ""), cleaner, raw_token)[:40],
                    })
        except Exception as exc:
            errors.append(f"notifications: {type(exc).__name__}")

    for repo in valid_repos[:5]:
        try:
            items = _get_json(f"https://api.github.com/repos/{repo}/issues?state=open&per_page={bounded}")
            open_items: list[dict] = []
            if isinstance(items, list):
                for item in items[:bounded]:
                    if not isinstance(item, dict):
                        continue
                    open_items.append({
                        "number": int(item.get("number", 0)),
                        "title": _sanitize_text(item.get("title", ""), cleaner, raw_token)[:200],
                        "is_pr": "pull_request" in item,
                        "url": _sanitize_text(item.get("html_url", ""), cleaner, raw_token)[:300],
                    })
            repo_digests.append({"repository": repo, "open_items": open_items})
        except Exception as exc:
            errors.append(f"{repo}: {type(exc).__name__}")

    total_items = len(notifications) + sum(len(entry["open_items"]) for entry in repo_digests)
    lines = [f"GitHub Read-Only Digest ({total_items} items, untrusted external text):"]
    if notifications:
        lines.append(f"- Unread notifications ({len(notifications)}):")
        for n in notifications[:5]:
            lines.append(f"  * [{n['repo']}] {n['title']} ({n['reason']})")
    for entry in repo_digests:
        lines.append(f"- {entry['repository']}: {len(entry['open_items'])} open issues/PRs")
        for it in entry["open_items"][:3]:
            kind_label = "PR" if it["is_pr"] else "Issue"
            lines.append(f"  * {kind_label} #{it['number']}: {it['title']}")
    if not notifications and not repo_digests and not errors:
        lines.append("- No unread notifications or configured repositories.")
    if errors:
        lines.append("- Warnings: " + ", ".join(errors))

    ok = not errors or bool(notifications or repo_digests)
    return {
        "ok": ok,
        "code": "ok" if ok else "fetch_failed",
        "untrusted_data": True,
        "notifications": notifications,
        "repositories": repo_digests,
        "total_items": total_items,
        "errors": errors,
        "summary_text": _sanitize_text("\n".join(lines), cleaner, raw_token),
    }
