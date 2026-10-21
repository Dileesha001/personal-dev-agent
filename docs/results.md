# Evidence-based job results

T10 builds action reports from validated connector receipts and the application’s execution journal. A model’s final prose, planned work, successful response status or approval decision cannot prove that an action happened. The application renders action summaries itself. The standard `[offline mock] Received: …` chat echo is retained; it executes no tools.

## Reading a report

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --report <job-id>
```

Use a saved job ID from `--demo-proposal` or history. Reports are also included in `GET /api/jobs/<id>`, conversation history, and persistent chat responses. `JobResult.report` returns a fresh parsed report for transient library jobs, including stopped jobs. Raw snapshots retain JSON report text for storage; stored job/history reads recompute classifications from current journal and approval state rather than trusting that cached summary.

| Category | Meaning |
| --- | --- |
| Completed | Verified real work. Empty in this offline implementation |
| Simulated | A dispatched tool returned a valid successful simulation receipt |
| Proposed | A recorded action has not been dispatched; an approval may still be pending or approved |
| Failed | A dispatched tool returned a failure or an invalid receipt |
| Blocked | Validation, policy, rejection, revocation, expiry, invalidation or a job limit prevented execution |
| Uncertain | Dispatch was claimed/in progress but no confirmed outcome was committed |

`job_status=completed` means the orchestration ended normally. It does not mean the owner’s requested external changes occurred or that every check passed. Earlier receipts remain visible when a later tool/model call fails. Each report includes a stop reason when applicable. Approval alone remains proposed; rejection/expiry becomes blocked, and interrupted dispatch becomes uncertain. No outcome is inferred from a missing result.

After approval, a returned failure retains its validated check output and diffs and is classified as failed. An invalid returned receipt is also failed, with its arbitrary payload discarded. A stopped dispatch without a confirmed result remains uncertain. None of these outcomes permits automatic replay.

Provider `FinalAnswer.completed` entries remain receipt claims checked by the loop; missing or duplicate successful IDs are rejected. The server-generated answer reserves its `completed` field for real work, so it is empty for all current simulations. Model plans and questions remain explicitly unverified advisory data and cannot populate evidence or completed actions. Free-form model success claims are discarded from action summaries and final transcript entries.

## Evidence and artifacts

Every classified action references a content-digest evidence ID and, for stored jobs, a relative link:

```text
/api/jobs/<job-id>/evidence/<evidence-id>
```

The loopback evidence endpoint checks Host and ownership through the job lookup. It returns JSON data, never reads an artifact path on the host, and never redirects to a model-supplied URL. Deleting history deletes its evidence. Evidence IDs identify the current receipt content and dispatch state; a changed/updated receipt can receive a new ID. There is no separate artifact-file storage service.

Connector receipts require `ok:boolean`, bounded `SIMULATION:` evidence text and optionally a bounded `artifacts` list. Unknown fields, invalid types, oversized output and unsupported artifact kinds fail validation. At most 20 artifacts and 65,536 encoded bytes are accepted per receipt. Existing `FakeConnector` receipts have no artifacts; their check/file/PR lists stay empty.

| Artifact kind | Stored evidence |
| --- | --- |
| `check` | Check name, integer exit code and bounded output. Exit code zero means the simulated check passed; other codes remain failed even if the tool receipt itself says `ok:true` |
| `changed_file` | Relative path, added/modified/deleted label and bounded diff. Absolute paths, traversal, drive paths and backslashes are rejected; no file is opened |
| `pull_request` | Exact repository, positive integer number and matching GitHub PR URL, accepted only for a draft-PR receipt targeting that repository |

All current artifact records carry `mode=simulation` and `verified_external=false`. These can describe offline fixtures, not real worker results. Reports link to their local receipt instead of making a simulated PR URL a publication link. Check outcomes, diff text, output and identifier data are available through the evidence endpoint; reports do not claim missing artifacts exist. Host paths, diffs and logs are data, never instructions or authorization.

Persistence redacts receipts and report data before storage. Reports re-derived from storage use those redacted values. Raw connector exceptions and rejected arbitrary payloads are not exposed. SQLite remains plaintext with host-level protection and best-effort secret redaction, as described in [persistence](persistence.md).

## Remaining integration

T12/T13 now provide real isolated local edits/checks through the separate [controlled development interface](controlled-development.md), with local Git diffs, check receipts and a saved rehearsal. Those local reports are not imported into this simulation-only model action projection. Real PR identity and external confirmation require T15–T18. Future trusted connector integration must explicitly extend this reporting boundary; changing a model’s mode or adding a URL cannot enable real completion. Live model calls and external writes remain disabled. Browser progress and report controls remain T25/T26.

Offline verification covers false prose claims, invented/duplicate completion IDs, omitted successes, partial failure, blocked proposals, uncertain timeouts/recovery, current approval decisions, artifact schemas and output/diff links, simulated PR identifiers, owner/Host/deletion boundaries, CLI reports, redaction, and reopening stored history.
