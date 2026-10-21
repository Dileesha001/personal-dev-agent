# Durable local development jobs

T14 adds `DurableDevelopmentService` around the scoped T13 Git/check executor. Use this interface for development jobs that need saved evidence, cancellation from another process, stable-request retry protection and cleanup after controller loss. Chat still uses mock replies; GitHub publication and browser integration remain later tasks.

## Submit and inspect

Supply the same validated plan described in [controlled development](controlled-development.md):

```python
from personal_dev_agent.worker.recovery import DurableDevelopmentService

service = DurableDevelopmentService(settings, worker)
result = service.submit(request_id="slug-fix-001", **plan)
report = result.report
saved = service.get(report["job_id"]).report
```

The request ID binds the owner, repository, exact base, ordered hash-bound edits, scopes, workspace, image, Docker context and execution limits. Repeating it with the same plan returns the saved job, including while it is running; a changed plan is rejected. Omitting it creates a fresh ID, returned in the report. Preserve it across client retries. Replacing the journal removes this protection.

Use the configured workspace and state path when running the local controls:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.worker.jobs --list
.\.venv\Scripts\python.exe -m personal_dev_agent.worker.jobs --report JOB_ID
.\.venv\Scripts\python.exe -m personal_dev_agent.worker.jobs --cancel JOB_ID
.\.venv\Scripts\python.exe -m personal_dev_agent.worker.jobs --recover
```

The equivalent Python controls are `service.cancel(job_id)` and `service.recover()`. Cancellation is durable and idempotent. A running controller polls it, stops active child processes and prevents subsequent check dispatch. Cleanup continues after cancellation. Work already completed remains recorded; a late cancellation does not undo a finished job.

## Saved state and process control

The companion SQLite database is beside `Settings.state_path`: `agent.sqlite3` produces `agent.development.sqlite3`. It has its own versioned schema and owner boundary. The default `local-owner` is a local namespace, not authentication; no development HTTP endpoint is exposed. Keep the journal when restarting. Its redacted plaintext reports are bounded to 2 MiB, with bounded partial check output. It currently has no automatic retention or delete command and is separate from chat's 30-day retention.

Checkout and container intents commit before creation or dispatch. Completed receipts, partial stdout/stderr, host-command state and cleanup outcomes persist independently of disposable resources. Owned checkouts live under `development-workspaces/<store-id>/<job-id>` beside the database, with an ownership marker. Storage failure before an intent prevents that dispatch. Unconfirmed cleanup retains its pending resource and consumes concurrency capacity until reconciled.

Trusted host Git and Docker clients use process-tree controls. On Windows they are assigned to a Job Object at process creation with kill-on-close; cancellation and death of a controller with running children were tested against children and grandchildren. Microsoft's [process attribute reference](https://learn.microsoft.com/en-us/windows/desktop/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute) documents assignment through the job-list attribute, and its [Job Objects guide](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) documents kill-on-close. On Linux an EOF watchdog supervisor stops the command's process group when its controller disappears; that path was verified inside Docker. Generated source still executes only in the isolated Linux worker.

## Recover without replay

Recovery checks the controller's PID and OS creation identity, a lease covering the job deadline plus grace, and an exclusive per-run OS lock. It does not take over a live locked run merely because a lease expired. Lock release after controller death can take a moment; a later recovery call can inspect it again.

Recovery preserves completed receipts and marks an unfinished phase or host command uncertain. It never reruns a check or edit automatically. Review interrupted evidence before submitting a fresh request ID. This prevents duplicate controller dispatch on retries; it does not claim exactly-once delivery to future external services.

Cleanup addresses only recorded resources. Containers must match the original local Docker endpoint and Engine ID, exact generated name, image ID and store/run/ownership labels. A missing container counts as absent only on that original runtime. Checkouts must match the computed owned path and marker; linked or reparse paths are refused. Unrelated directories and same-name containers are preserved. Cleanup errors remain visible and retryable; restore the original runtime or investigate the exact resource rather than pruning broadly or deleting the journal. A machine restart requires a subsequent recovery invocation.

`DevelopmentService.run`, the rehearsal CLI and raw `DockerWorker` calls remain single-shot building blocks. Their ordinary cleanup does not supply durable ownership or retry protection; use the wrapper above for those guarantees. Local commit identities and diffs remain evidence, with publication state `not_published`.

## Verification

The saved [cancellation/retry evidence](evidence/t14-cancel-and-retry.json) and [controller-loss evidence](evidence/t14-controller-recovery.json) record actual Docker execution. They preserve the baseline and partial final-check output, confirm owned-resource cleanup, and show that retrying adds no execution events. The suite also checks concurrent claims, changed-request rejection, owner boundaries, storage failure before dispatch, failed cleanup capacity, live locks, redaction, marker mismatches and real symlink refusal. See the [task checklist](task-list.md) for the final verification counts.
