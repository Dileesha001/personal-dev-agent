# Deployable authenticated API (T24)

The application now exposes an ASGI 3 factory at
`personal_dev_agent.web.asgi:create_app`. The loopback preview and hosted API
share one authenticated router. No AWS resources or live model calls are made
by this task. Browser chat continues to use persisted offline jobs.

## Run the local preview

Follow [owner secret setup](owner-authentication.md), then run:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --web
```

The preview always binds `127.0.0.1`; it has no public-bind option. It requires
`AGENT_OWNER_SECRET`, which is now accepted by central configuration without
retaining it in the Settings object. Missing/invalid secrets produce a sanitized
CLI configuration error. The stdlib HTTP server remains a local preview only.

## Run the deployable entry point

Install the optional locked runtime (the normal offline install remains free
of third-party dependencies):

```powershell
.\.venv\Scripts\uv.exe sync --locked --extra web
```

Set `AGENT_OWNER_SECRET` as for the preview. Set `AGENT_PUBLIC_ORIGIN` to the
exact lowercase HTTPS origin through which the owner will access the site,
for example `https://agent.example.com`. It must contain no path, query,
credentials or wildcard. `AGENT_WORKSPACE` must exist and its SQLite state
must be on persistent storage. The HTML, JavaScript and CSS are served from the
same origin as the API; cross-origin frontend hosting is unsupported.

With an existing certificate and key, the direct TLS launch shape is:

```powershell
$env:AGENT_PUBLIC_ORIGIN = 'https://agent.example.com'
.\.venv\Scripts\python.exe -m uvicorn personal_dev_agent.web.asgi:create_app --factory --host 127.0.0.1 --port 8443 --workers 1 --no-proxy-headers --no-access-log --no-server-header --limit-concurrency 16 --h11-max-incomplete-event-size 16384 --timeout-keep-alive 5 --timeout-graceful-shutdown 10 --ssl-certfile PATH_TO_CERTIFICATE --ssl-keyfile PATH_TO_KEY
```

The example binds only loopback. Routing a public HTTPS origin to it, obtaining
certificates, choosing the production identity service and provisioning hosting
remain T28 work. A direct browser connection to `https://127.0.0.1:8443` instead
requires that exact public-origin setting and a trusted certificate for that IP.
Certificates and secrets must stay outside tracked files.

Use exactly one process and one instance: the T23 session and login-throttle
stores are process-local. Restarting invalidates sessions. Multiple API instances,
workers and ephemeral storage require replacement session/identity and state
backends before adoption. The factory rejects `WEB_CONCURRENCY` values other
than `1`; the server's explicit `--workers` option must also remain `1`.

The application trusts the HTTPS scheme supplied by the ASGI runtime, not
`Forwarded`, `X-Forwarded-Host` or `X-Forwarded-Proto` headers. The direct TLS
command disables proxy-header interpretation. A future reverse proxy must be
private, sanitize forwarding headers and configure only its exact trusted peers
in the runtime; do not enable unrestricted forwarded-header trust. Header receipt
before ASGI dispatch, raw connection limits and TLS are runtime/ingress concerns;
application body deadlines begin once the runtime supplies the request scope.

## Request and response contract

All API routes except `POST /api/login` require the owner's session and matching
server-side state owner. Authentication is checked before reading a private body
and again immediately before dispatch. Client-supplied owner/provider/connector
fields are rejected. Unknown approval/connector API routes are authenticated
and then return 404; no new external-action routes are enabled.

| Method | Path | Behavior |
| --- | --- | --- |
| POST | `/api/login` | JSON object with only `secret`; sets a session cookie |
| GET | `/api/session` | Confirms current owner session |
| POST | `/api/logout` | Revokes current session; clears cookie; empty body |
| POST | `/api/chat` | JSON `message`, optional `conversation_id` and `request_id` |
| GET | `/api/conversations` | Owner's saved conversations |
| GET, DELETE | `/api/conversations/{id}` | Read or delete an inactive owner conversation |
| GET | `/api/jobs/{id}` | Saved owner job |
| GET | `/api/jobs/{id}/evidence/{evidence_id}` | Saved owner evidence |

Hosted mutations, including login/logout, require `Origin` equal to the configured
HTTPS origin. Requests must have the configured Host and HTTPS scheme.
Cross-site/same-site Fetch Metadata and mismatched Origin headers are rejected.
No CORS permission is returned. Cookies are HttpOnly, SameSite=Strict, host-only
and Secure on the hosted entry point. The preview permits absent Origin for local
CLI clients and omits Secure because its transport is HTTP loopback.

Only canonical paths are accepted: no query strings, encoded aliases, mount
prefix, trailing slash or traversal into assets. Duplicate headers (including
split cookies), ambiguous lengths, transfer encoding and compressed bodies are
rejected. The ASGI body reader also caps streams without Content-Length.

| Boundary | Limit |
| --- | --- |
| Login body | 4,096 bytes |
| Other request bodies | 16,384 bytes |
| Headers supplied to application | 64 fields, 32,768 combined name/value bytes |
| Path | 2,048 characters |
| JSON response | 1,048,576 bytes; larger saved responses return 503 |
| Bodies currently being received / requests being served | 8 |
| Synchronous controller operations | 4, with no unbounded dispatch queue |
| Concurrent chat jobs | `AGENT_MAX_CONCURRENT_JOBS` (default 1) |
| Total ASGI body receipt | 5 seconds by default, including slow trickles |
| Dispatch deadline, measured from ASGI request entry | 30 seconds by default |
| Response send | 5 seconds |

`AGENT_HTTP_BODY_TIMEOUT_SECONDS` and `AGENT_HTTP_REQUEST_TIMEOUT_SECONDS`
configure positive finite seconds, at most 30 and 120 respectively; body deadline
must not exceed request deadline. The loopback preview separately applies a
five-second absolute header/body receipt deadline and a 30-second cooperative
job cancellation timer.

Body timeout returns 408. Dispatch timeout returns 504 and signals the existing
job cancellation mechanism. Disconnect or ASGI task cancellation also signals
cancellation. Synchronous storage/controller work cannot be forcibly killed:
a timed-out operation keeps its capacity slot until it exits. Shutdown signals
active operations and stops new admissions. A timeout does not undo a committed
job or prove that no work occurred. Reuse the same `request_id` for the same
payload and inspect persisted state; the adapter never retries a submitted job.
T25 now adds [browser recovery/history/cancellation controls](browser-jobs.md) and asynchronous offline job submission.

JSON must be a UTF-8 object. Duplicate keys, non-finite constants, malformed
identifiers, unsupported fields and oversized messages are rejected. Every
application error has a stable `code` and a safe human-readable `error` string,
for example `{"code":"authentication_required","error":"Owner login required"}`.
Status codes include 400, 401, 403, 404, 405, 408, 409, 413, 415, 429, 431, 500,
503 and 504. Known routes with unsupported methods include an Allow header.
Server exceptions never return raw paths, secrets or tracebacks. Transport errors
rejected by the ASGI runtime before invoking the application use that runtime's
response format.

Successful and failed application responses preserve no-store, nosniff,
frame denial and the existing CSP, and add no-referrer; hosted responses add HSTS.
Preview access logging and the documented runtime access logging are disabled.

## Verification

The offline API suite exercises real persisted chat/retry/history/deletion plus
HTTPS metadata, CSRF, Secure cookies, framing ambiguity, streamed size limits,
slow-body deadlines, mid-upload session revocation, bounded admission,
disconnect/cancellation, retained capacity after timeout and sanitized errors.
Existing owner, preview, configuration, persistence and approval checks remain
part of regression verification.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_api tests.test_owner_auth tests.test_web tests.test_history_web tests.test_config tests.test_state tests.test_approvals -v
```

An explicit optional integration test launches the locked Uvicorn runtime on
loopback TLS, creates a temporary certificate, verifies it on the client, and
checks login, durable chat/retry, origin rejection, deletion and logout. Its
certificate generator uses the existing GitHub extra's cryptography dependency;
no cloud credentials, model calls or infrastructure are involved.

```powershell
.\.venv\Scripts\uv.exe sync --locked --extra web --extra github
.\.venv\Scripts\python.exe -m unittest tests.integration.test_api_https -v
```

Protocol/runtime references: [ASGI HTTP specification](https://asgi.readthedocs.io/en/stable/specs/www.html),
[Uvicorn configuration](https://github.com/encode/uvicorn/blob/master/docs/settings.md),
and [Python HTTP server scope](https://docs.python.org/3.14/library/http.server.html).

T25 adds `POST /api/jobs`, `GET /api/requests/{request_id}` and
`POST /api/jobs/{job_id}/cancel`; see the [browser-job API contract](browser-jobs.md).
Accepted asynchronous jobs have their own lifetime and continue after an HTTP
disconnect. Application shutdown also signals the browser controller.
