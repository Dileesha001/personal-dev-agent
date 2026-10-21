# Local job state and recovery

T08 implemented on 21 October 2026. `AgentService` persists application jobs through `StateStore` using standard-library SQLite. Default location: `data/agent.sqlite3` inside the workspace. Database files and journals are ignored by Git. No dependency or cloud service was added.

## Stored records

| Record | Contents |
| --- | --- |
| Conversations | Trusted owner, ID, redacted title, creation and last job-activity timestamps |
| Jobs | Conversation, optional stable request ID, input/scope digest, state, timestamps, run lease, scope/limits, checkpoint |
| Messages | Ordered system/user/assistant/tool messages, call IDs and proposals, atomically checkpointed |
| Tool attempts | Proposal/arguments, proposed/in-progress/succeeded/failed/denied/uncertain state, sanitized result |
| Plans | Immutable versioned JSON, owner/job/scope/mode, policy version, SHA-256 digest |
| Approval requests | Plan/version/digest binding, pending/approved/rejected/revoked/expired/invalidated status, creation time and 15-minute expiry |
| Approval events | Durable approve/reject/revoke/invalidate decisions, dispatch claims and receipts; cascades with history |
| Retry guards | Owner-scoped request-ID digests retained after content deletion |

CLI and production loopback preview use the persistent service. Transient library calls to `run_job()` or `reply()` remain available without storage unless a checkpoint callback is supplied. SQLite connections are short-lived, foreign keys/cascades are enabled, and transactions serialize competing writes. T09 migrates schema v1 to v2 transactionally while preserving history; unsupported schema versions fail without overwriting the file. See the [approval workflow](approvals.md) for review, decisions and single-use simulated resume.

Conversations group jobs and transcripts. Each submission starts a new job; history is not automatically replayed as executor input. Browser history controls and loading past conversation context remain T25 work. Existing page submissions are stored; API/CLI clients can supply a conversation ID to group later submissions.

## Recovery and retries

A dispatch intent commits before a tool reaches the offline child. Storage failure aborts the job and closes the runner. A dispatched call without a committed result becomes `uncertain`; recovery does not infer success or repeat it.

Jobs have a single initial run claim. An approved paused simulation can receive one additional claim for its exact stored step. Running leases last the whole-job timeout plus 30 seconds; another service leaves unexpired leases alone. Queued jobs must be claimed within 30 seconds. Startup and each submission classify expired running leases and abandoned queued jobs as `interrupted`. Recovery activity refreshes retention so uncertain evidence remains reviewable. No background worker resumes these jobs.

Unexpected service exceptions attempt immediate interruption of their own job. If storage is unavailable, recovery uses the last committed state after lease expiry. This recovers records, not exactly-once external delivery. Real connector reconciliation remains T18 work. T14 implements process-tree controls and resource recovery for the separate local development interface described below.

Development jobs use a [companion durable journal](development-recovery.md), with a separate schema, request binding, owner namespace, process identity/lock checks and exact owned-resource cleanup. Its database sits beside the chat database with the suffix `.development.sqlite3`. It currently has no automatic retention/deletion and does not share chat history routes or imply authenticated remote access. Preserve it for retry guards and interrupted-job evidence.

Send a stable `request_id` for each logical request and reuse the same payload and configuration scope on retries. Concurrent requests with that ID return the existing job; changed input/scope conflicts. A conversation cannot have two queued/running jobs. Completed/interrupted jobs cannot be claimed again. The only resume path is a current unused approval for an `approval_required` job. Deliberate new work requires a new request ID and its own approval for any simulated write.

Deletion/retention preserves only the request-ID digest, so a delayed retry conflicts instead of running again. Requests without an ID cannot be identified as duplicates of another independent submission. Replacing the entire database removes retry protection; it is not normal recovery. Backup/restore validation remains T36 work.

## History and deletion

From the repository root in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --message 'Hello' --request-id hello-001
.\.venv\Scripts\python.exe -m personal_dev_agent --history
.\.venv\Scripts\python.exe -m personal_dev_agent --history --conversation <conversation-id>
.\.venv\Scripts\python.exe -m personal_dev_agent --message 'Next message' --conversation <conversation-id> --request-id hello-002
.\.venv\Scripts\python.exe -m personal_dev_agent --delete-conversation <conversation-id>
```

Replace placeholders with saved IDs. Deletion removes the inactive conversation, jobs, messages, tools, plans, and approvals. Active jobs must finish or be classified interrupted first. It does not delete remote resources or undo actions.

| Loopback API | Behavior |
| --- | --- |
| `POST /api/chat` | Message plus optional conversation_id/request_id; return saved IDs, state, reply and offline mode |
| `GET /api/conversations` | List local conversations |
| `GET /api/conversations/<id>` | Jobs and message snapshots for a conversation |
| `GET /api/jobs/<id>` | Checkpoint, tool journal, plans and approvals; internal run claim/input fingerprint omitted |
| `DELETE /api/conversations/<id>` | Delete inactive history; reject active jobs and cross-origin requests |

Loopback binding and Host/Origin protections remain. Conflicts return 409; errors omit SQL paths and raw exceptions. No approval or external mutation endpoint is enabled.

T10 adds [evidence-based reports](results.md) to job/history reads and persistent chat responses. `GET /api/jobs/<id>/evidence/<digest>` resolves an owner-scoped receipt or validated simulated artifact. Reads derive the current report from the journal and approval decisions, including rejection, expiry and uncertain recovery; no schema migration is required. CLI `--report <job-id>` renders the same evidence and stop reasons.

## Retention and privacy

Default retention: **30 days of inactivity**, configurable from 1–365 with `AGENT_HISTORY_RETENTION_DAYS`. Cleanup runs on startup/submission, not at an exact wall-clock deadline. Only inactive conversations older than the threshold are purged. Plans, pending/expired approvals, messages and results share that lifetime. Owner-scoped request-ID digests/timestamps remain indefinitely as retry guards; they hold no prompts, titles, tool arguments, or results.

`AGENT_STATE_PATH` is relative to the workspace unless absolute. It must resolve inside that workspace, refer to a file, and use lowercase .sqlite3/.sqlite/.db, matching the Git ignore rules. Validation creates no database; service startup does.

Storage is local plaintext SQLite protected by host file permissions, not application encryption. Store lookups/changes enforce a trusted owner ID. The loopback service fixes it as `local-owner`; request bodies cannot select it. T23 must bind this to authenticated identity before hosting.

Before persistence, best-effort redaction removes known credential values from sensitive environment variables, sensitive JSON fields, bearer tokens, private-key blocks, and common credential patterns/assignments. Provider objects, raw environment mappings, and runtime credentials are not stored. Arbitrary unlabelled secrets may resemble ordinary text; chat is not a credential store. T09 blocks approval if redaction altered executable arguments and validates the exact current proposal again at dispatch.

SQLite secure deletion is enabled for database pages. It does not guarantee erasure from backups, filesystem snapshots, or physical media. No external mandatory audit-retention period is configured for this local scaffold; T36 will address backup/restore.

## Verification

Tests cover reopening saved state, committed intent visible before dispatch, pending plan/digest/expiry, concurrent retries, active leases, abandoned queues, uncertain recovery without replay, failure before dispatch, owner isolation, deletion/cascades, retry guards after cleanup, redaction, schema rejection, CLI history, and HTTP history/retry/deletion. All verification is offline.

Verified on 21 October 2026: **all 72 tests passed**. The example environment validated, `git diff --check` found no whitespace errors, and Git confirmed the default database path is ignored. No external resource or model calls were made for T08.
