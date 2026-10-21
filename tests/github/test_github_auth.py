"""Explicit offline GitHub-extra tests; no GitHub credentials/network used."""
import base64
import copy
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from personal_dev_agent.github.auth import (
    AppAuthentication, AppCredential, GitHubAPI, GitHubError, OWNER, OWNER_ID,
    REPOSITORY, REPOSITORY_ID, PERMISSIONS, validate_app,
)
from personal_dev_agent.github.setup import SetupSession, make_server, manifest
from personal_dev_agent.github.vault import CredentialVault, protect


ACCOUNT = {"login": OWNER, "id": OWNER_ID, "type": "User"}
APP = {"id": 12345, "client_id": "Iv23.test-app", "slug": "test-private-app", "owner": ACCOUNT,
       "permissions": PERMISSIONS.copy(), "events": []}
REPO = {"id": REPOSITORY_ID, "full_name": REPOSITORY, "private": True, "owner": ACCOUNT}
INSTALLATION = {"id": 45678, "app_id": APP["id"], "account": ACCOUNT, "target_type": "User",
                "repository_selection": "selected", "permissions": PERMISSIONS.copy(), "events": [], "suspended_at": None}


class FakeAPI:
    def __init__(self):
        self.calls = []
        self.app = copy.deepcopy(APP)
        self.installations = [copy.deepcopy(INSTALLATION)]
        self.repositories = [copy.deepcopy(REPO)]
        self.token_permissions = PERMISSIONS.copy()
        self.extra_selection = False
        self.negative_access = False
        self.expiry = datetime.now(timezone.utc) + timedelta(minutes=59)
        self.token_suffix = ""

    def request(self, method, path, bearer=None, body=None):
        self.calls.append((method, path, bearer, body))
        if path == "/app":
            return self.app
        if path.startswith("/app/installations?"):
            return self.installations
        if method == "POST" and path.endswith("/access_tokens"):
            return {"token": self.token_suffix + "fixture_token_" + ("s" if "repository_ids" in body else "f") * 30,
                    "permissions": self.token_permissions, "expires_at": self.expiry.isoformat()}
        if path.startswith("/installation/repositories?"):
            repositories = self.repositories
            if self.extra_selection and bearer.endswith("f" * 30):
                repositories = self.repositories + [{**REPO, "id": 123}]
            return {"total_count": len(repositories), "repositories": repositories}
        if path == "/repos/" + REPOSITORY:
            return REPO
        if path == "/repos/Dileesha001/personal-dev-agent":
            if self.negative_access:
                return {"id": 999}
            raise GitHubError("github_http_404")
        if method == "DELETE" and path == "/installation/token":
            return {}
        raise AssertionError((method, path))


class GitHubAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pem = cls.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()).decode()
        cls.credential = AppCredential(APP["id"], APP["client_id"], cls.pem)

    def test_jwt_signature_claims_and_secret_repr(self):
        jwt = self.credential.jwt(now=10000)
        header, claims, signature = jwt.split(".")
        decode = lambda part: base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
        self.assertEqual(json.loads(decode(header)), {"alg": "RS256", "typ": "JWT"})
        self.assertEqual(json.loads(decode(claims)), {"iat": 9940, "exp": 10540, "iss": APP["client_id"]})
        self.key.public_key().verify(decode(signature), (header + "." + claims).encode(), padding.PKCS1v15(), hashes.SHA256())
        self.assertNotIn("PRIVATE KEY", repr(self.credential))

    def test_github_tokens_are_redacted_and_vault_files_are_excluded(self):
        from personal_dev_agent.state.redaction import SecretRedactor
        from personal_dev_agent.policy.workspace import _DENIED_NAMES
        from fnmatch import fnmatchcase
        token = "ghs_" + "a" * 36
        self.assertNotIn(token, SecretRedactor({}).clean("output " + token))
        self.assertTrue(any(fnmatchcase("app.dpapi", pattern) for pattern in _DENIED_NAMES))
        from personal_dev_agent.worker.docker import _payload, WorkerError
        with self.assertRaises(WorkerError):
            _payload({"main.py": "print('test')", "app.dpapi": "fixture-encrypted-key"}, "main.py", "python")

    def test_success_scopes_token_checks_full_selection_and_revokes_both(self):
        api = FakeAPI()
        result = AppAuthentication(self.credential, api).verify()
        self.assertEqual(result["repository_id"], REPOSITORY_ID)
        self.assertTrue(result["unselected_source_repository_denied"])
        self.assertEqual([call[3] for call in api.calls if call[0] == "POST"],
                         [{"repository_ids": [REPOSITORY_ID], "permissions": PERMISSIONS}, {"permissions": PERMISSIONS}])
        self.assertEqual(len([call for call in api.calls if call[0] == "DELETE"]), 2)
        self.assertNotIn("fixture_token", json.dumps(result))

    def test_opaque_long_dotted_tokens_supported_but_header_injection_refused(self):
        from personal_dev_agent.github.auth import valid_bearer
        api = FakeAPI()
        api.token_suffix = "header." + "a-b_" * 100 + "."
        result = AppAuthentication(self.credential, api).verify()
        self.assertTrue(result["verification_token_revoked"])
        self.assertEqual(len([call for call in api.calls if call[0] == "DELETE"]), 2)
        from personal_dev_agent.state.redaction import SecretRedactor
        long_token = "ghs_123_" + "a-b_" * 100 + ".payload.signature"
        self.assertEqual(SecretRedactor({}).clean(long_token), "[REDACTED]")
        for token in ("short", "a" * 8193, "x" * 30 + "\r\nInjected:yes", "a " * 20):
            self.assertFalse(valid_bearer(token))

    def test_wrong_app_owner_or_permissions_never_mints_token(self):
        for mutation in ({"owner": {**ACCOUNT, "id": 1}}, {"id": 999}, {"permissions": {"contents": "read", **PERMISSIONS}}, {"events": ["push"]}):
            with self.subTest(mutation=mutation):
                api = FakeAPI()
                api.app.update(mutation)
                with self.assertRaises(GitHubError):
                    AppAuthentication(self.credential, api).verify()
                self.assertFalse(any(call[0] == "POST" for call in api.calls))

    def test_installation_all_repos_wrong_owner_suspended_or_extra_permissions_refused(self):
        for mutation in ({"repository_selection": "all"}, {"account": {**ACCOUNT, "id": 1}},
                         {"suspended_at": "now"}, {"permissions": {**PERMISSIONS, "contents": "write"}}):
            with self.subTest(mutation=mutation):
                api = FakeAPI()
                api.installations[0].update(mutation)
                with self.assertRaises(GitHubError):
                    AppAuthentication(self.credential, api).verify()
                self.assertFalse(any(call[0] == "POST" for call in api.calls))

    def test_extra_selected_repository_refused_even_when_narrow_token_is_correct(self):
        api = FakeAPI()
        api.extra_selection = True
        with self.assertRaisesRegex(GitHubError, "extra_repositories"):
            AppAuthentication(self.credential, api).verify()
        self.assertEqual(len([call for call in api.calls if call[0] == "DELETE"]), 2)

    def test_repository_transfer_visibility_and_rename_refused_and_token_revoked(self):
        for mutation in ({"id": 999}, {"private": False}, {"full_name": "owner/elsewhere"}, {"owner": {**ACCOUNT, "id": 1}}):
            with self.subTest(mutation=mutation):
                api = FakeAPI()
                api.repositories[0].update(mutation)
                with self.assertRaises(GitHubError):
                    AppAuthentication(self.credential, api).verify()
                self.assertTrue(any(call[0] == "DELETE" for call in api.calls))

    def test_unexpected_access_to_source_repository_refused(self):
        api = FakeAPI()
        api.negative_access = True
        with self.assertRaisesRegex(GitHubError, "unselected_repository"):
            AppAuthentication(self.credential, api).verify()
        self.assertEqual(len([call for call in api.calls if call[0] == "DELETE"]), 2)

    def test_token_permission_or_expiry_mismatch_revokes_token(self):
        for kind in ("permissions", "expiry"):
            api = FakeAPI()
            if kind == "permissions":
                api.token_permissions = {**PERMISSIONS, "contents": "write"}
            else:
                api.expiry += timedelta(days=2)
            with self.assertRaises(GitHubError):
                AppAuthentication(self.credential, api).verify()
            self.assertTrue(any(call[0] == "DELETE" for call in api.calls))

    def test_no_installation_or_multiple_installations_refused(self):
        for count in (0, 2):
            api = FakeAPI()
            api.installations = [INSTALLATION] * count
            with self.assertRaisesRegex(GitHubError, "exactly_one"):
                AppAuthentication(self.credential, api).verify()

    def test_transport_never_follows_redirect_or_uses_environment_proxy(self):
        from personal_dev_agent.github.auth import NoRedirect
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example"))
        api = GitHubAPI()
        with patch.object(api.opener, "open", side_effect=OSError("fixture-private-value")) as opened:
            with self.assertRaisesRegex(GitHubError, "^github_transport_failed$"):
                api.request("GET", "/app", "fixture-secret")
            req = opened.call_args.args[0]
            self.assertEqual(req.full_url, "https://api.github.com/app")
        for path in ("https://evil.example", "//evil", "/../app", "/app#fragment"):
            with self.assertRaisesRegex(GitHubError, "invalid_github_auth_request"):
                api.request("GET", path)

    def test_manifest_private_metadata_only_without_oauth_or_webhooks(self):
        value = manifest("http://127.0.0.1:12345")
        self.assertFalse(value["public"])
        self.assertFalse(value["request_oauth_on_install"])
        self.assertFalse(value["hook_attributes"]["active"])
        self.assertEqual(value["default_permissions"], PERMISSIONS)
        self.assertEqual(value["default_events"], [])

    def test_real_dpapi_roundtrip_ciphertext_tamper_and_no_plaintext_file(self):
        if os.name != "nt":
            self.fail("This explicit Windows vault suite must run on Windows")
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            workspace.mkdir()
            vault = CredentialVault(workspace, root=Path(directory) / "vault")
            vault.save(self.credential)
            raw = vault.path.read_bytes()
            self.assertNotIn(b"PRIVATE KEY", raw)
            self.assertEqual(vault.load().pem, self.pem)
            with self.assertRaisesRegex(GitHubError, "already_configured"):
                vault.save(self.credential)
            with self.assertRaises(GitHubError):
                protect(raw[:30] + b"tampered" + raw[38:], decrypt=True)
            with self.assertRaisesRegex(GitHubError, "outside_workspace"):
                CredentialVault(workspace, root=workspace / "secrets")

    def test_setup_callback_state_replay_and_no_secret_on_page(self):
        from types import SimpleNamespace
        saved = []
        vault = SimpleNamespace(path=Path("does-not-exist-test-vault"), save=saved.append)
        api = FakeAPI()
        session = SetupSession(vault, api=api)
        for query in ({"state": ["wrong"], "code": ["code1234567890"]},
                      {"state": [session.nonce, session.nonce], "code": ["code1234567890"]}):
            with self.assertRaises(GitHubError):
                session.callback(query)
        self.assertFalse(api.calls)
        converted = {**APP, "pem": self.pem, "client_secret": "must-not-persist", "webhook_secret": "unused"}
        with patch.object(api, "request", return_value=converted):
            session.callback({"state": [session.nonce], "code": ["code1234567890"]})
        self.assertEqual(len(saved), 1)
        self.assertNotIn("pem", session.report)
        self.assertNotIn("must-not-persist", json.dumps(session.report))
        with self.assertRaisesRegex(GitHubError, "replayed"):
            session.callback({"state": [session.nonce], "code": ["code1234567890"]})

    def test_setup_loopback_host_origin_and_csrf_controls(self):
        from types import SimpleNamespace
        session = SetupSession(SimpleNamespace(path=Path("does-not-exist-test-vault")), api=FakeAPI())
        server = make_server(session)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def request(method, path, body=None, headers=None):
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                connection.request(method, path, body, headers or {})
                response = connection.getresponse()
                result = response.status, response.read(), dict(response.getheaders())
                connection.close()
                return result
            status, body, headers = request("GET", "/setup/" + session.nonce)
            self.assertEqual(status, 200)
            self.assertIn(b"Metadata read-only", body)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(request("GET", "/setup/" + session.nonce, headers={"Host": "evil.example"})[0], 403)
            self.assertEqual(request("GET", "/setup/wrong")[0], 404)
            self.assertEqual(request("POST", "/verify", urlencode({"state": session.nonce}))[0], 403)
            self.assertEqual(request("POST", "/verify", "state=wrong", {"Origin": f"http://127.0.0.1:{server.server_port}"})[0], 400)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
