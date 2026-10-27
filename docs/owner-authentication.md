# Owner authentication (T23)

The loopback server requires a single owner secret before startup. In PowerShell,
create a fresh random secret in the same terminal:

```powershell
$env:AGENT_OWNER_SECRET = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```

Copy its value from the terminal into a password manager (it can be inspected with
`$env:AGENT_OWNER_SECRET`), then start the server:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --web
```

Open the printed loopback URL and paste the secret into Owner access secret.
Do not commit the secret or put it into a URL. Missing or short secrets fail
startup before binding the server. Restart with a new secret to rotate access.

`POST /api/login` accepts JSON with a `secret` field. Login uses constant-time
comparison of SHA-256 digests and limits attempts to five per minute across this
single-owner process. It returns an opaque random session in an HttpOnly,
SameSite=Strict cookie. Sessions expire after 30 minutes without sliding renewal;
server restart invalidates them. At most 16 sessions are retained in memory.
`GET /api/session` checks authentication and `POST /api/logout` revokes the
presented token server-side and clears its cookie. The UI clears displayed chat
on logout and preserves the draft if a chat request encounters expiry.

All API reads, chat writes and deletion require a valid session and a matching
server-side store owner (`local-owner`). Client payloads cannot select an owner.
StateStore continues to scope conversations, jobs, evidence and approval actions
by owner. Approval/connector HTTP operations are not implemented yet; unknown
API routes still pass the authentication gate before returning 404. Existing
CLI operations remain trusted local owner operations.

Host validation and same-origin checks apply to login and mutations. The cookie
omits Secure only because this server binds exclusively to HTTP loopback. This
is not a hosted identity service: HTTPS, Secure cookies, production authentication,
request time limits and proxy handling are covered by the [T24 ASGI API](deployable-api.md); production identity and infrastructure remain T28 work.
The public HTML/assets contain no saved conversations or secrets. Request paths
and authentication bodies are not logged. Browser chat remains offline.

Verification: dedicated HTTP tests cover anonymous endpoints, forged cookies,
bad login, throttling, logout replay, exact expiry, restart invalidation,
cross-origin login/logout, foreign record access and mismatched store ownership.
Existing authenticated web/history, persistence, configuration and approval tests
are also rerun. No cloud resources or live inference are needed.

T24 fixed central configuration accepting the owner-secret variable, added sanitized
CLI startup failures, and moved routing into a shared preview/HTTPS API module.
The hosted entry point uses Secure cookies and exact origin validation; see its
[deployment contract and verification](deployable-api.md).
