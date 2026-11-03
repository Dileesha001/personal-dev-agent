# T35 acceptance jobs

The 3 November 2026 run is **in progress**, not release complete. Evidence is
saved separately for live repository inspection, real isolated worker execution,
and simulated boundary scenarios. No paid model call was made by this run.

Run the repeatable boundary checks with:

```powershell
.\.venv\Scripts\python.exe deployment/verify_acceptance.py --report docs/evidence/t35-boundary-scenarios.json
```

All nine scenarios passed. Controlled transports simulate owner rejection,
cancellation, failed baseline/final worker checks, revoked credentials, session
expiry, quota exhaustion, funding expiry, hosted expiry shutdown, and draft-PR
publication. These exercise the production policy and journal code but do not
establish live provider, credential revocation or cloud shutdown acceptance.
Every scenario is explicitly marked `SIMULATION` in its receipt. The runner
removes inherited service configuration, uses empty AWS credential files,
requires one passing test without skips per scenario, and bounds execution.

Live sandbox inspection verified the actual default branch `main` at
`7989d1fb1bcb5606d8cac335325d527be7837ad3` through the sandbox-only GitHub App
write profile. The ordinary read profile correctly refused its expanded
permissions. Session tokens were revoked on exit. See
[inspection](evidence/t35-inspection.json).

The [worker receipt](evidence/t35-worker.json) records a new durable job on
that base: baseline passes, regression exposes the whitespace defect, final
checks pass, and only `slug.py` and `tests/test_slug.py` change. The original
baseline test is preserved. The worker uses the existing pinned Docker image,
without network or credentials. Its checkout and three containers were cleaned;
the source checkout was untouched. An earlier proposal was correctly refused
before checks because it replaced baseline test text; its
[refusal receipt](evidence/t35-worker-initial-refusal.json) is retained.

Publication preparation encountered `github_transport_failed` during a remote
read and was retried successfully without replaying the worker. The exact
[publication proposal](proposals/t35-publication.json) binds branch
`agent/slug-fix-t35-20261103`, commit
`9cf4cf6c68a75f7d3fa81a1a4f2ad31ed5b352d1`, the two-file diff, validation
receipts and draft PR text. The owner approved its exact digest in this session.
Publication requires the
exact proposal review described in [the first-job contract](first-agent-job.md).
The first dispatch created and verified the tree, commit and branch, then
stopped at its session budget before submitting the PR. Its
[durable stop receipt](evidence/t35-publication-budget-stop.json) preserves
those successful steps. Resumption reconciled existing objects and created
exactly one open draft [PR #3](https://github.com/Dileesha001/personal-dev-agent-sandbox/pull/3)
at the approved commit. The publication validates the exact base/head, draft
status, title/body, repository identity and one matching PR, and revokes its
session token before returning. See [live result](evidence/t35-publication-created.json).
An additional execution reconciled all four successful steps to identical results,
adding four success events and zero new dispatch intents; see
[reconciliation result](evidence/t35-publication.json).
T17's existing PR is historical evidence and is not counted as a new T35 publication.

The strict offline run executed 452 tests. The GitHub (64), AWS (32) and Bedrock
(7) suites passed without skips. The main suite (349) had one error and one skip
because this process lacked Windows symlink privileges. Both affected tests
then passed in a separate Windows administrator run. This is a combined check
result, not a green strict full-suite run. Details and log digests are in
[verification](evidence/t35-verification.json).

Remaining acceptance: the live-model release path and required device checks. Live operational
failure exercises must retain their own receipts rather than being inferred
from simulated boundary checks. T35 stays unchecked until these gates pass.
