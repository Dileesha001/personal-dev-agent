"""Trusted hosted GitHub credential boundary; never a browser or model tool.

Only a dedicated broker role may read the pinned App key. Downstream stages
receive a narrowly scoped installation token in memory, not the signing key.
No default cloud session or live activation is created on import.
"""
from dataclasses import dataclass, field
from datetime import datetime
import json
import re
import time

from .auth import (AppAuthentication, AppCredential, GitHubAPI, GitHubError,
                   READ_PERMISSIONS, WRITE_PERMISSIONS, REPOSITORY_ID,
                   valid_bearer, validate_repository)
from .reader import APP_ID, INSTALLATION_ID

ACCOUNT = "145305170734"
REGION = "ap-southeast-2"
BROKER_ROLES = {"read": "personal-dev-agent-github-read-broker",
                "publish": "personal-dev-agent-github-publish-broker"}


@dataclass(frozen=True)
class SecretBinding:
    arn: str
    version_id: str
    client_id: str
    purpose: str = "read"

    def __post_init__(self):
        if (not isinstance(self.arn, str) or not re.fullmatch(
                r"arn:aws:secretsmanager:ap-southeast-2:145305170734:secret:personal-dev-agent/connectors/github-[A-Za-z0-9]{6}", self.arn)
                or not isinstance(self.version_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{32,64}", self.version_id)
                or not isinstance(self.client_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", self.client_id)
                or not isinstance(self.purpose, str) or self.purpose not in BROKER_ROLES):
            raise GitHubError("github_hosted_binding_invalid")


class PinnedAppSecret:
    def __init__(self, binding, sts, secrets, *, admitted):
        if type(binding) is not SecretBinding or not callable(admitted):
            raise GitHubError("github_hosted_binding_invalid")
        self.binding, self.sts, self.secrets, self.admitted = binding, sts, secrets, admitted

    def load(self):
        if self.admitted() is not True:
            raise GitHubError("github_hosted_disabled")
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            identity = self.sts.get_caller_identity()
            role = BROKER_ROLES[self.binding.purpose]
            if (identity.get("Account") != ACCOUNT or not isinstance(identity.get("Arn"), str)
                    or not re.fullmatch(r"arn:aws:sts::145305170734:assumed-role/" + re.escape(role)
                                        + r"/[A-Za-z0-9_+=,.@-]{2,64}", identity["Arn"])):
                raise GitHubError("github_hosted_identity_mismatch")
            if self.admitted() is not True:
                raise GitHubError("github_hosted_disabled")
            result = self.secrets.get_secret_value(SecretId=self.binding.arn, VersionId=self.binding.version_id)
        except (BotoCoreError, ClientError):
            raise GitHubError("github_hosted_secret_unavailable") from None
        if self.admitted() is not True:
            raise GitHubError("github_hosted_disabled")
        try:
            value = result["SecretString"]
            if (result["ARN"] != self.binding.arn or result["VersionId"] != self.binding.version_id
                    or not isinstance(value, str) or len(value.encode("utf-8")) > 20000):
                raise ValueError
            def unique(pairs):
                output = {}
                for key, item in pairs:
                    if key in output:
                        raise ValueError
                    output[key] = item
                return output
            data = json.loads(value, object_pairs_hook=unique)
            if (not isinstance(data, dict) or set(data) != {"app_id", "client_id", "pem"}
                    or data["app_id"] != APP_ID or data["client_id"] != self.binding.client_id):
                raise ValueError
            return AppCredential(**data)
        except (KeyError, ValueError, TypeError, UnicodeError):
            raise GitHubError("github_hosted_secret_invalid") from None


def runtime_secret(binding, *, admitted, session=None):
    """Freeze one temporary role credential identity and pin both SDK endpoints."""
    import boto3
    from botocore.config import Config
    from personal_dev_agent.adapters.models.bedrock_transport import _bound_client
    if type(binding) is not SecretBinding or not callable(admitted) or admitted() is not True:
        raise GitHubError("github_hosted_disabled")
    session = boto3.Session(region_name=REGION) if session is None else session
    credentials = session.get_credentials()
    if credentials is None:
        raise GitHubError("github_hosted_identity_mismatch")
    frozen = credentials.get_frozen_credentials()
    if not frozen.token:
        raise GitHubError("github_hosted_identity_mismatch")
    config = Config(region_name=REGION, connect_timeout=2, read_timeout=4,
        retries={"total_max_attempts": 1}, ignore_configured_endpoint_urls=True,
        proxies={}, signature_version="v4")
    auth = {"aws_access_key_id": frozen.access_key, "aws_secret_access_key": frozen.secret_key,
            "aws_session_token": frozen.token}
    clients = {}
    for service in ("sts", "secretsmanager"):
        clients[service] = session.client(service, endpoint_url=f"https://{service}.{REGION}.amazonaws.com",
                                          config=config, **auth)
        _bound_client(clients[service])
    return PinnedAppSecret(binding, clients["sts"], clients["secretsmanager"], admitted=admitted)


@dataclass
class ScopedInstallationToken:
    token: str = field(repr=False)
    expires_at: float
    purpose: str
    _api: object = field(repr=False)

    def close(self):
        if self.token is not None:
            # Retain the token after failed revocation so trusted owner recovery
            # can retry cleanup; never serialize it as job evidence.
            self._api.request("DELETE", "/installation/token", self.token)
            self.token = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class HostedTokenBroker:
    def __init__(self, source, *, api=None, publish_authorized=None):
        if type(source) is not PinnedAppSecret:
            raise GitHubError("github_hosted_binding_invalid")
        self.source = source
        self.api = GitHubAPI() if api is None else api
        self.publish_authorized = publish_authorized

    def issue(self):
        purpose = self.source.binding.purpose
        if purpose == "publish" and (self.publish_authorized is None or self.publish_authorized() is not True):
            raise GitHubError("github_hosted_approval_required")
        credential = self.source.load()
        # Verify the installation's actual write profile before narrowing the
        # returned token. The verifier revokes all its own temporary probes.
        verification = AppAuthentication(credential, self.api, permissions=WRITE_PERMISSIONS).verify()
        if verification["installation_id"] != INSTALLATION_ID:
            raise GitHubError("github_hosted_installation_mismatch")
        if self.source.admitted() is not True:
            raise GitHubError("github_hosted_disabled")
        if purpose == "publish" and self.publish_authorized() is not True:
            raise GitHubError("github_hosted_approval_required")
        permissions = READ_PERMISSIONS if purpose == "read" else WRITE_PERMISSIONS
        minted = self.api.request("POST", f"/app/installations/{INSTALLATION_ID}/access_tokens",
            credential.jwt(), {"repository_ids": [REPOSITORY_ID], "permissions": permissions.copy()})
        token = minted.get("token") if isinstance(minted, dict) else None
        if not valid_bearer(token):
            raise GitHubError("github_invalid_installation_token")
        result = ScopedInstallationToken(token, 0, purpose, self.api)
        try:
            result.expires_at = datetime.fromisoformat(minted["expires_at"].replace("Z", "+00:00")).timestamp()
            if (minted.get("permissions") != permissions or not time.time() < result.expires_at <= time.time() + 3660):
                raise GitHubError("github_token_permissions_or_expiry_mismatch")
            listing = self.api.request("GET", "/installation/repositories?per_page=100", token)
            if (not isinstance(listing, dict) or listing.get("total_count") != 1
                    or not isinstance(listing.get("repositories"), list) or len(listing["repositories"]) != 1):
                raise GitHubError("github_selected_repository_scope_mismatch")
            validate_repository(listing["repositories"][0])
            if self.source.admitted() is not True:
                raise GitHubError("github_hosted_disabled")
            if purpose == "publish" and self.publish_authorized() is not True:
                raise GitHubError("github_hosted_approval_required")
            return result
        except BaseException as error:
            result.close()
            if isinstance(error, (KeyError, ValueError, TypeError, AttributeError)):
                raise GitHubError("github_hosted_token_invalid") from None
            raise
