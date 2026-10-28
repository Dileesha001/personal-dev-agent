# Persisted browser jobs (T25)

The authenticated browser now opens saved conversations, submits bounded offline
jobs, follows their saved progress, and inspects tool receipts. The conversation
list and messages survive page reloads because SQLite is authoritative.
Run the [local preview](owner-authentication.md) or the [HTTPS API](deployable-api.md),
log in, choose a saved conversation or New chat, and send a message.

Chat is still offline. Each message creates a separate bounded mock-model job in
the chosen conversation. Saving prior messages does not imply a live reasoning
session or enable repository, worker, GitHub or AWS actions. Existing saved
simulated-tool jobs can be inspected from history, including their evidence.
Saved simulated proposals now support [browser action review](browser-action-review.md).

## Browser behavior

- The conversation sidebar lists the owner's saved conversations by update time.
  Selecting one restores its user/assistant messages and saved jobs.
- New chat starts a new conversation on the first accepted message. Follow-up
  messages retain that conversation ID.
- An accepted submission returns its job and conversation IDs immediately. The
  browser polls saved state about every 1.2 seconds while following an active or
  uncertain job, and every 10 seconds while idle. Refresh, reconnect, page focus
  and visibility recovery read state; they never submit another job.
- Progress shows queued/running/terminal status, model steps, tool attempts,
  accounted tokens, errors and stop reasons from saved checkpoints. No fabricated
  percentage is displayed. Evidence expands into saved receipts fetched through
  authenticated endpoints. Every receipt remains explicitly a simulation, and
  external work is never inferred from model prose.
- Cancel job records cancellation intent and signals the browser controller's
  cancellation event. The UI waits for a saved terminal outcome. A job already
  completed can remain completed if completion won the race.
- A network error preserves the message and request ID. Refresh saved state first;
  Retry saved message resends exactly the original payload and request ID, even
  if the draft has since been edited. No new message can be sent until this
  submission is resolved. A received job ID is retained across page reloads.
- Expired sessions hide and clear private conversation content. Logging in again
  restores saved state and the unsent draft. Explicit logout clears the tab's
  saved selection, pending message and draft; it does not delete server history
  or silently cancel an already accepted job.

The selected conversation ID, unsent draft, and immutable pending message/request
ID are kept in same-origin sessionStorage for that tab. No owner secret or session
cookie is stored there by the app. Draft and pending-message text are exact user
input, before server redaction; explicit logout clears them. If browser storage
is unavailable, in-memory recovery still works until the tab reloads. Reopening a
closed tab is not guaranteed; use the server's saved history to inspect outcomes.

Navigation during a running job does not create another job. Recovered jobs
select their conversation unless the owner deliberately navigated elsewhere.
Saved message and receipt content is rendered as text, never executable HTML.

## API additions

All routes use the same T23/T24 owner, HTTPS/origin, request-size and error gates.

| Method | Path | Contract |
| --- | --- | --- |
| POST | `/api/jobs` | JSON `message`, required stable `request_id`, optional `conversation_id`; returns `job_id`, `conversation_id`, `status`, `mode` |
| GET | `/api/requests/{request_id}` | Resolve an owner's saved request after a lost response; returns the saved job or 404 |
| POST | `/api/jobs/{job_id}/cancel` | Empty body; records cancellation intent and signals controlled execution; returns current saved job |

Submission normally returns 202 while queued/running; an idempotent retry can
return 200 for an already terminal job. Reusing a request ID with changed input
returns 409. Rejected capacity returns 429 without creating an orphan job or
consuming a new request ID. Retries of an existing request still resolve at full
capacity. Deleting history does not make old request IDs reusable.

The existing synchronous `/api/chat` remains compatible and shares the same job
capacity. The browser uses `/api/jobs` instead. Client payloads cannot choose a
provider, connector, owner, tools or execution scope. Browser jobs use only the
mock model with no offered tools; live models and remote writes remain disabled.

## Execution, cancellation and recovery

A small per-process controller persists admission, then runs the job in a bounded
thread pool. It shares `AGENT_MAX_CONCURRENT_JOBS` with synchronous chat, offers no
unbounded queue, and uses the existing isolated offline model-call process and
job deadline. Accepted jobs have their own cancellation events, independent of
HTTP request lifetimes. Losing the submission response or refreshing the page
does not cancel or replay an accepted job.

Queued cancellation prevents claim. Running cancellation is cooperative; its
intent is persisted in the existing snapshot and carried through later
checkpoints. This is a backward-compatible snapshot change without a schema
migration. Cancellation endpoints cannot signal another owner's job. A running
job launched by a separate CLI/controller is not claimed to be cancellable by
this browser process; the endpoint returns a conflict.

Application shutdown stops new submissions and signals controlled jobs. This is
not a durable distributed execution queue: after a process crash, a queued job
becomes interrupted after its 30-second claim window, and a running job becomes
interrupted after its saved lease expires (job deadline plus 30 seconds). Reads
now apply the existing stale-record recovery, so history updates without having
to submit a new job. A retry returns the same saved interrupted job; nothing is
automatically re-executed. The owner can inspect it and deliberately send a new
request. Production background execution/state/session backends remain hosting
work under T28; retain the single-process/instance constraint from T24.

## Verification (27 October 2026)

116 relevant Python tests passed with no skips: 93 API/owner/browser-job/state/
approval/configuration/preview checks including real local HTTPS, plus 23 report
and evidence checks. The old report HTTP fixture now authenticates and explicitly
checks anonymous evidence rejection.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_api tests.test_owner_auth tests.test_web tests.test_history_web tests.test_config tests.test_state tests.test_approvals tests.test_browser_jobs tests.integration.test_api_https -q
.\.venv\Scripts\python.exe -m unittest tests.test_reports -q
```

The explicit browser integration uses installed Chrome headlessly and Node 24
built-ins, with temporary state and fake providers. It passed login/history and
receipt inspection, HTML-injection text handling, a deliberately lost submission
response, reload with the original job, follow-up grouping, cancellation, session
expiry/draft preservation/relogin, explicit logout and a 390-pixel no-overflow
check. Desktop and narrow screenshots were inspected. This is basic T25 UI QA;
T27's full accessibility/device acceptance is still pending.

```powershell
node tests/integration/browser_chat.mjs
```

The browser fixture is test-only and supplies a deliberately slow model so
running/cancelled states can be observed. It binds loopback, uses a temporary
Chrome profile and SQLite workspace, and shuts down through a temporary marker
file. No cloud credentials, live inference, external tools or resources are used.
See the [verification record](evidence/t25-browser-jobs.json).
