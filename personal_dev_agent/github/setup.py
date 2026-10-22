"""One-time loopback manifest handshake. No secret inputs or outputs in chat."""
import argparse
from datetime import datetime, timezone
import html
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

from .auth import (AppAuthentication, AppCredential, GitHubAPI, GitHubError, OWNER,
                   REPOSITORY, READ_PERMISSIONS, validate_app)
from .vault import CredentialVault


def manifest(base_url):
    return {"name": "Dileesha001 Personal Dev Agent", "url": "https://github.com/Dileesha001/personal-dev-agent",
            "description": "Private sandbox-only developer agent. T15 authentication: read-only metadata.",
            "redirect_url": base_url + "/callback", "public": False,
            "hook_attributes": {"url": "https://github.com/Dileesha001/personal-dev-agent", "active": False},
            "default_permissions": {"metadata": "read"},
            "default_events": [], "request_oauth_on_install": False}


class SetupSession:
    def __init__(self, vault, *, api=None, report_path=None):
        self.vault, self.api = vault, GitHubAPI() if api is None else api
        self.nonce = secrets.token_urlsafe(32)
        self.created = time.monotonic()
        self.callback_used = False
        self.report_path = report_path
        self.report = {"status": "awaiting_registration", "scope": REPOSITORY, "permissions": {"metadata": "read"}}
        self.slug = None
        if vault.path.exists():
            app = validate_app(self.api.request("GET", "/app", vault.load().jwt()), vault.load().app_id)
            self.slug = app["slug"]
            self.callback_used = True
            self.report["status"] = "awaiting_installation_verification"

    def save_report(self):
        if self.report_path:
            self.report_path.write_text(json.dumps(self.report, indent=2) + "\n", encoding="utf-8")

    def callback(self, query):
        if (set(query) != {"state", "code"} or any(len(values) != 1 for values in query.values())
                or not secrets.compare_digest(query["state"][0], self.nonce)
                or not re.fullmatch(r"[A-Za-z0-9_=-]{10,200}", query["code"][0])
                or time.monotonic() - self.created > 1800 or self.callback_used):
            raise GitHubError("invalid_or_replayed_github_setup_callback")
        # Codes are single-use. Never silently replay an uncertain conversion.
        self.callback_used = True
        converted = self.api.request("POST", "/app-manifests/" + query["code"][0] + "/conversions", body={})
        app = validate_app(converted)
        try:
            credential = AppCredential(app["id"], app["client_id"], app["pem"])
        except (KeyError, TypeError):
            raise GitHubError("github_manifest_missing_credential") from None
        self.vault.save(credential)
        # Client/OAuth and webhook secrets are unused and deliberately discarded.
        self.slug = app["slug"]
        self.report.update(status="awaiting_installation_verification", app_id=app["id"], app_slug=self.slug,
                           credential_storage="Windows current-user DPAPI outside workspace")
        self.save_report()

    def verify(self):
        verified = AppAuthentication(self.vault.load(), self.api).verify()
        self.report.update(status="verified", **verified)
        self.save_report()
        return verified


def make_server(session, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Callback code, capability URL and HTTP headers never enter logs.

        def reply(self, status, message):
            raw = message.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; form-action 'self' https://github.com; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(raw)

        def allowed(self):
            return self.headers.get_all("Host") == [f"127.0.0.1:{self.server.server_port}"] and time.monotonic() - session.created <= 1800

        def page(self):
            base = f"http://127.0.0.1:{self.server.server_port}"
            if session.report["status"] == "verified":
                return "<h1>GitHub App verified</h1><p>Sandbox only; metadata read-only. Verification tokens revoked. You can close this tab.</p>"
            if session.slug:
                return ('<h1>Install and verify</h1><p>Choose <strong>Only select repositories</strong> and '
                    '<strong>personal-dev-agent-sandbox</strong> only. Review metadata read-only; grant no other permissions.</p>'
                    f'<p><a target="_blank" rel="noreferrer" href="https://github.com/apps/{session.slug}/installations/new">Open GitHub installation</a></p>'
                    '<p>After installing, return here.</p><form method="post" action="/verify">'
                    f'<input type="hidden" name="state" value="{session.nonce}"><button>Verify installation and revoke test tokens</button></form>')
            encoded = html.escape(json.dumps(manifest(base)), quote=True)
            return ('<h1>Private GitHub App setup</h1><p>Owner: Dileesha001. Target: personal-dev-agent-sandbox only.</p>'
                '<p>Metadata read-only. No code, issues, PR, workflow, organization or account access. Webhooks and OAuth disabled.</p>'
                '<p>Review GitHub’s registration before confirming. Keep the App private. Credentials return directly to this local backend '
                'and are encrypted for your Windows user outside the repository. Do not paste credentials into chat.</p>'
                f'<form method="post" action="https://github.com/settings/apps/new?state={session.nonce}">'
                f'<input type="hidden" name="manifest" value="{encoded}"><button>Review registration on GitHub</button></form>')

        def do_GET(self):
            if not self.allowed():
                return self.reply(403, "Invalid host or expired setup session")
            parsed = urlsplit(self.path)
            if parsed.path == "/setup/" + session.nonce and not parsed.query:
                return self.reply(200, self.page())
            if parsed.path == "/callback":
                try:
                    session.callback(parse_qs(parsed.query, keep_blank_values=True, max_num_fields=5))
                except (GitHubError, ValueError) as error:
                    safe = str(error) if isinstance(error, GitHubError) else "invalid_setup_callback"
                    return self.reply(400, html.escape(safe))
                self.send_response(303)
                self.send_header("Location", "/setup/" + session.nonce)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            return self.reply(404, "Not found")

        def do_POST(self):
            if (not self.allowed() or self.path != "/verify"
                    or self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}"
                    or self.headers.get("Transfer-Encoding") is not None):
                return self.reply(403, "Invalid setup request")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= 256:
                    raise ValueError
                query = parse_qs(self.rfile.read(length).decode("ascii"), max_num_fields=2)
                if set(query) != {"state"} or query["state"] != [session.nonce]:
                    raise ValueError
                session.verify()
            except (GitHubError, ValueError) as error:
                safe = str(error) if isinstance(error, GitHubError) else "invalid_setup_request"
                return self.reply(400, html.escape(safe) + "<p>Correct the GitHub installation, then return and verify again.</p>")
            return self.reply(200, self.page())

    server = HTTPServer(("127.0.0.1", port), Handler)
    server.timeout = 1
    return server


def main():
    parser = argparse.ArgumentParser(description="Private sandbox GitHub App setup; secrets never printed")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--report", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--read-permissions", action="store_true", help="Verify the exact T16 read-only profile")
    args = parser.parse_args()
    try:
        vault = CredentialVault(args.workspace)
        if args.verify:
            report = AppAuthentication(vault.load(), permissions=READ_PERMISSIONS if args.read_permissions else None).verify()
            print(json.dumps(report, indent=2))
            if args.report:
                args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            return
        if args.read_permissions:
            raise GitHubError("github_read_profile_requires_verify")
        # Establish protected storage before requesting a key from GitHub.
        vault._secure_root()
        session = SetupSession(vault, report_path=args.report)
        session.save_report()
        with make_server(session) as server:
            print(f"Setup: http://127.0.0.1:{server.server_port}/setup/{session.nonce}", flush=True)
            while time.monotonic() - session.created < 1800 and session.report["status"] != "verified":
                server.handle_request()
            print("Setup finished: " + session.report["status"], flush=True)
    except GitHubError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
