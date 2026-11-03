# T36 recovery and teardown

The live drill on 3 November 2026 backed up all **seven hosted owner
conversations**, decrypted the archive and restored the same history locally and
in a disposable DynamoDB table in account `145305170734`, Sydney. The archive
uses Windows current-user DPAPI and is kept under ignored `.setup-temp/`; its
ciphertext digest and location are in [the live receipt](evidence/t36-live-recovery.json).
No conversation contents or plaintext backup are published as evidence.

The disposable stack reached `UPDATE_ROLLBACK_COMPLETE` after an intentionally
invalid log-retention update. Its restored state was unchanged. A second restore
was denied by DynamoDB's atomic absence condition, and teardown refused the
nonempty retained table. After the exact restored test item was conditionally
removed, the stack reached `DELETE_COMPLETE` and the retained table's absence
was independently confirmed. Production conversations and hosting were retained.
This tests deployed resource removal using a disposable recovery stack; it does
not claim deletion of production owner data. The earlier full application and
worker clone removals remain in [the deployment guide](deployment-and-teardown.md).

An initial cleanup attempt asked CloudFormation for a description-only update;
AWS correctly returned “No updates are to be performed.” Cleanup resumed against
the same rolled-back stack without recreating resources or replaying restoration.
The teardown planner now accepts a stable `UPDATE_ROLLBACK_COMPLETE`, with the
same exact-resource/template checks; failed rollback remains ineligible.

## Backup and restore

`personal_dev_agent.state.backup` exports a consistent SQLite transaction from
either `StateStore` or the hosted `CloudStateStore`. Archives bind the owner,
format, image digest and creation time. Restore validates the bounded image,
exact supported schema, integrity, foreign keys and row ownership before writing.
The SHA-256 detects corruption; the CLI's DPAPI envelope provides confidentiality
and tamper protection. Treat decrypted images and restored databases as private.

Use the existing owner identity, not a replacement ID. Create destination
directories first and choose new archive/database filenames:

```powershell
.\.venv\Scripts\python.exe -m deployment.conversation_backup backup-hosted --owner OWNER_SUBJECT --archive .setup-temp/conversations.dpapi
.\.venv\Scripts\python.exe -m deployment.conversation_backup backup-local --owner local-owner --database data/state.sqlite3 --archive .setup-temp/local-conversations.dpapi
.\.venv\Scripts\python.exe -m deployment.conversation_backup restore-local --owner OWNER_SUBJECT --archive .setup-temp/conversations.dpapi --database .setup-temp/restored-state.sqlite3
```

Hosted backup derives the table and owner from the exact production stack and
uses a consistent read. Local restore uses exclusive creation: existing
destinations, final-path links and SQLite sidecars are refused. Archives are
also created exclusively. The CLI never prints conversation contents.

Restoration preserves history, evidence, plans, request identities and deletion
tombstones. Queued/running jobs become `interrupted`, controller leases are
cleared, in-progress tool attempts become `uncertain`, and pending/approved
approvals are revoked with audit events. Completed receipts and consumed
decisions remain historical evidence. Restore dispatches nothing. Reusing a
saved request must not start its work again; inspect uncertain external outcomes
before creating a fresh job and obtaining fresh approval.

Cloud restoration is the trusted owner function `restore_cloud(archive, table,
owner_id=...)`. Bind the target through `runtime_table`, stop its producers and
use a new empty owner state record. It performs one conditional put and refuses
an existing record; it provides no overwrite or merge mode. Transport uncertainty
propagates for read-only inspection, without automatic retry. The live rehearsal
uses this function against the disposable table, never the production table.

## Recovery boundaries

These archives contain conversation state only. They do not restore credentials,
Cognito identities/MFA, browser sessions, admission controls, usage reservations,
worker ownership journals, publication journals, source workspaces or deployment
artifacts. Keep those systems' existing recovery and exact-resource procedures;
never reset usage accounting or infer that a historical approval authorizes a
new dispatch. Provision identity separately and preserve the owner's subject.

DPAPI recovery requires the original Windows user/machine protection context.
This drill does not establish recovery after losing that Windows identity, an
off-device backup, cross-platform decryption or complete regional disaster
recovery. Copying a `.dpapi` file alone does not establish those capabilities.
The local restored database is plaintext and remains private under `.setup-temp/`.
No backup or private history was uploaded to GitHub or the model.

## Other drills and removal

The fresh [Docker cancellation and controller-loss receipts](evidence/t36-docker/)
confirm retained partial output, exact worker/checkout cleanup and zero new
execution events when the original request is retried. The third real Docker
test refuses cleanup of an identically named container without ownership labels.
This verifies interrupted-job recovery beyond changing conversation status.

The fresh [GitHub revocation check](evidence/t36-github-revocation.json) revokes a
disposable installation token and observes GitHub HTTP 401 afterward. It also
reconciles existing draft PR #4 without repository writes or journal changes.
The reusable verifier retains its internal T35 label; this is a fresh T36 run.
The App key, installation, setup login and owner MFA remain configured.

[Final hosted health](evidence/t36-hosted-health.json) confirms all five
production stacks healthy, no active owned cloud worker, both shutdown rules
enabled, admission restored, public HTTPS 200 and anonymous history 401.
Hosted chat still uses the offline mock. Real production emergency shutdown and
restoration were established in [T32](operational-controls.md); this task does
not repeat an owner-visible alert or change production admission.

To repeat the recovery drill with current credit eligibility and setup login:

```powershell
.\.venv\Scripts\python.exe -m deployment.verify_recovery
.\.venv\Scripts\python.exe -m deployment.verify_recovery --run --report docs/evidence/t36-live-recovery.json
```

`--run` creates a short-lived pay-per-request DynamoDB stack, subject to the
existing Free-plan gate. It performs no model call or worker launch. A failure
leaves its exact stack ID and private archive in a timestamped recovery
directory. Inspect the recorded stack and state before proceeding. If rollback
has completed and cleanup was interrupted before removing the restored item,
`--resume .setup-temp/t36-recovery-TIMESTAMP --run` resumes that same drill.
It is not a generic replay/recovery command for arbitrary failure phases.

For actual production retirement, first stop admission/producers and make a
verified protected backup. Inventory retained conversations, identities, logs,
queue messages, object versions and artifacts. Review an exact teardown plan
and explicitly decide what owner data to retain or delete before any purge.
The existing teardown tool deliberately refuses nonempty retained resources;
T36 adds no production purge bypass. Preserve the human setup role/profile and
keep Greenfield outside scope. Retained production resources can continue to
consume credits after execution shutdown.

## Verification

All **465 strict offline tests** passed with zero failures, errors or skips
(358 main, 64 GitHub, 36 AWS, 7 Bedrock SDK), under Windows administrator
privileges for real symlink and DPAPI checks. All **17 final targeted checks**
passed, including a rehashed SQLite trigger hidden behind an internal-looking
name. That final schema-filter adjustment was covered by the targeted rerun
after the full suite had started. All **three real Docker recovery tests** passed. PowerShell returned 1
for redirected unittest stderr as `NativeCommandError`; the log records
`Ran 3 tests / OK`, and the completion receipt preserves both facts.

The earlier sandbox run could not exercise privileged symlinks/DPAPI or
access Docker's named pipe; it is superseded by the successful privileged
runs. The [completion receipt](evidence/t36-completion.json) binds suite
receipts, live results, implementation files and private logs by SHA-256.
