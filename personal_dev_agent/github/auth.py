"""Pinned GitHub App authentication with exact, explicit permission profiles."""
import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler, HTTPSHandler


OWNER = "Dileesha001"
OWNER_ID = 181053167
REPOSITORY = "Dileesha001/personal-dev-agent-sandbox"
REPOSITORY_ID = 1418471514
PERMISSIONS = {"metadata": "read"}
READ_PERMISSIONS = {"metadata": "read", "contents": "read", "issues": "read", "pull_requests": "read"}
WRITE_PERMISSIONS = {**READ_PERMISSIONS, "contents": "write", "pull_requests": "write"}
API_VERSION = "2026-03-10"


def valid_bearer(value):
    # Tokens are opaque and may change format; only constrain safe header data.
    return (isinstance(value, str) and 20 <= len(value) <= 8192
            and re.fullmatch(r"[A-Za-z0-9._~+/-]+={0,2}", value) is not None)


class GitHubError(ValueError):
    """Fixed error code only; never echo API bodies, tokens or key material."""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _owner(value):
    return (isinstance(value, dict) and value.get("login") == OWNER
            and type(value.get("id")) is int and value["id"] == OWNER_ID and value.get("type") == "User")


def validate_app(value, app_id=None, *, permissions=None):
    permissions = PERMISSIONS if permissions is None else permissions
    if (not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] <= 0
            or (app_id is not None and value["id"] != app_id)
            or not _owner(value.get("owner")) or value.get("permissions") != permissions
            or value.get("events") != [] or not isinstance(value.get("slug"), str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", value["slug"])):
        raise GitHubError("github_app_identity_or_permissions_mismatch")
    return value


def validate_repository(value):
    if (not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] != REPOSITORY_ID
            or value.get("full_name") != REPOSITORY or value.get("private") is not True
            or not _owner(value.get("owner"))):
        raise GitHubError("github_repository_identity_or_visibility_mismatch")


@dataclass(frozen=True)
class AppCredential:
    app_id: int
    client_id: str
    pem: str = field(repr=False)

    def __post_init__(self):
        if (type(self.app_id) is not int or self.app_id <= 0
                or not isinstance(self.client_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", self.client_id)
                or not isinstance(self.pem, str) or not 100 <= len(self.pem) <= 16384):
            raise GitHubError("invalid_github_app_credential")
        self.key()

    def key(self):
        try:
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
            from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
            key = load_pem_private_key(self.pem.encode("ascii"), password=None)
            if not isinstance(key, RSAPrivateKey) or key.key_size < 2048:
                raise ValueError
            return key
        except ImportError:
            raise GitHubError("github_crypto_extra_required") from None
        except (ValueError, TypeError, UnicodeError):
            raise GitHubError("invalid_github_app_private_key") from None

    def jwt(self, now=None):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        now = int(time.time() if now is None else now)
        def encode(data):
            return base64.urlsafe_b64encode(data).rstrip(b"=")
        unsigned = b".".join(encode(_json(value).encode()) for value in (
            {"alg": "RS256", "typ": "JWT"}, {"iat": now - 60, "exp": now + 540, "iss": self.client_id}))
        return (unsigned + b"." + encode(self.key().sign(unsigned, padding.PKCS1v15(), hashes.SHA256()))).decode()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHubAPI:
    def __init__(self):
        # No ambient proxy, netrc, gh login, cookies or redirect credential forwarding.
        self.opener = build_opener(ProxyHandler({}), HTTPSHandler(), NoRedirect())

    def request(self, method, path, bearer=None, body=None):
        if (method not in {"GET", "POST", "DELETE"} or not isinstance(path, str)
                or not re.fullmatch(r"/[A-Za-z0-9_/?=&.:-]+", path) or ".." in path or "//" in path):
            raise GitHubError("invalid_github_auth_request")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION,
                   "User-Agent": "personal-dev-agent-auth", "Content-Type": "application/json"}
        if bearer is not None:
            headers["Authorization"] = "Bearer " + bearer
        request = Request("https://api.github.com" + path, headers=headers, method=method,
                          data=None if body is None else _json(body).encode())
        try:
            with self.opener.open(request, timeout=10) as response:
                raw = response.read(524289)
                if len(raw) > 524288:
                    raise GitHubError("github_response_too_large")
                return {} if not raw else json.loads(raw)
        except HTTPError as error:
            code = error.code
            error_headers = error.headers or {}
            limited = code == 429 or (code == 403 and (error_headers.get("Retry-After") is not None
                       or error_headers.get("X-RateLimit-Remaining") == "0"))
            error.close()
            if limited:
                raise GitHubError("github_rate_limited") from None
            raise GitHubError(f"github_http_{code}") from None
        except (URLError, TimeoutError, OSError):
            raise GitHubError("github_transport_failed") from None
        except GitHubError:
            raise
        except (ValueError, UnicodeError):
            raise GitHubError("github_invalid_response") from None


class AppAuthentication:
    def __init__(self, credential, api=None, *, permissions=None):
        self.credential, self.api = credential, GitHubAPI() if api is None else api
        self.permissions = PERMISSIONS.copy() if permissions is None else dict(permissions)
        if self.permissions not in (PERMISSIONS, READ_PERMISSIONS, WRITE_PERMISSIONS):
            raise GitHubError("github_unsupported_permission_profile")

    def verify(self):
        """Issue one narrowly scoped in-memory token, verify, then revoke it."""
        jwt = self.credential.jwt()
        app = validate_app(self.api.request("GET", "/app", jwt), self.credential.app_id, permissions=self.permissions)
        installations = self.api.request("GET", "/app/installations?per_page=100", jwt)
        if not isinstance(installations, list) or len(installations) != 1:
            raise GitHubError("github_exactly_one_installation_required")
        installation = installations[0]
        if (not isinstance(installation, dict) or not _owner(installation.get("account"))
                or installation.get("app_id") != self.credential.app_id
                or installation.get("repository_selection") != "selected"
                or installation.get("permissions") != self.permissions or installation.get("events") != []
                or installation.get("suspended_at") is not None or installation.get("target_type") != "User"
                or type(installation.get("id")) is not int or installation["id"] <= 0):
            raise GitHubError("github_installation_scope_mismatch")
        minted = self.api.request("POST", f"/app/installations/{installation['id']}/access_tokens", jwt,
            {"repository_ids": [REPOSITORY_ID], "permissions": self.permissions})
        token = minted.get("token") if isinstance(minted, dict) else None
        if not valid_bearer(token):
            raise GitHubError("github_invalid_installation_token")
        try:
            try:
                expiry = datetime.fromisoformat(minted["expires_at"].replace("Z", "+00:00")).timestamp()
            except (KeyError, TypeError, ValueError, AttributeError):
                raise GitHubError("github_invalid_token_expiry") from None
            if minted.get("permissions") != self.permissions or not time.time() < expiry <= time.time() + 3660:
                raise GitHubError("github_token_permissions_or_expiry_mismatch")
            listing = self.api.request("GET", "/installation/repositories?per_page=100", token)
            if (not isinstance(listing, dict) or listing.get("total_count") != 1
                    or not isinstance(listing.get("repositories"), list) or len(listing["repositories"]) != 1):
                raise GitHubError("github_selected_repository_scope_mismatch")
            validate_repository(listing["repositories"][0])
            # A narrowed token alone cannot prove the installation's wider selection.
            selected = self._selection_listing(jwt, installation)
            if (not isinstance(selected, dict) or selected.get("total_count") != 1
                    or not isinstance(selected.get("repositories"), list) or len(selected["repositories"]) != 1):
                raise GitHubError("github_installation_has_extra_repositories")
            validate_repository(selected["repositories"][0])
            repository = self.api.request("GET", "/repos/" + REPOSITORY, token)
            validate_repository(repository)
            try:
                self.api.request("GET", "/repos/Dileesha001/personal-dev-agent", token)
            except GitHubError as error:
                if str(error) != "github_http_404":
                    raise
            else:
                raise GitHubError("github_unselected_repository_accessible")
            return {"verified_at": datetime.now(timezone.utc).isoformat(), "app_id": app["id"], "app_slug": app["slug"],
                    "installation_id": installation["id"], "owner": OWNER, "owner_id": OWNER_ID,
                    "repository": REPOSITORY, "repository_id": REPOSITORY_ID, "private": True,
                    "repository_selection": "selected", "permissions": self.permissions.copy(),
                    "unselected_source_repository_denied": True, "verification_token_revoked": True,
                    "publication": "not_published"}
        finally:
            self.api.request("DELETE", "/installation/token", token)

    def _selection_listing(self, jwt, installation):
        minted = self.api.request("POST", f"/app/installations/{installation['id']}/access_tokens", jwt,
                                 {"permissions": self.permissions})
        token = minted.get("token") if isinstance(minted, dict) else None
        if not valid_bearer(token):
            raise GitHubError("github_invalid_installation_token")
        try:
            try:
                expiry = datetime.fromisoformat(minted["expires_at"].replace("Z", "+00:00")).timestamp()
            except (KeyError, TypeError, ValueError, AttributeError):
                raise GitHubError("github_invalid_token_expiry") from None
            if minted.get("permissions") != self.permissions or not time.time() < expiry <= time.time() + 3660:
                raise GitHubError("github_token_permissions_or_expiry_mismatch")
            return self.api.request("GET", "/installation/repositories?per_page=100", token)
        finally:
            self.api.request("DELETE", "/installation/token", token)
