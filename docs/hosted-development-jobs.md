# T43 hosted development jobs

Status: implementation in progress, offline foundation only. T43 is **not
complete**. No T43 stack, permission, model call, worker or live-admission change
has been applied. T42 remains open.

The new development service accepts a completed owner-bound model job whose
saved answer is a JSON object containing `edits` and `regression_edits`. Each edit
has only `path`, `expected_sha256` and `content`. The submitted proposal must
equal that saved answer. The owner separately selects the read/write paths and a
stable request identifier. Model text cannot choose credentials, launch
templates, commands, limits, repositories or approval decisions.

The API-facing service commits the owner grant, shared active slot, conservative
worker reservation and reference-only development outbox in one transaction. It
does not read GitHub, upload source or launch compute. Its submit/read/cancel
routes are implemented in the transport-independent router and disabled unless
a development service is explicitly injected. The production Lambda factory
does not inject one yet. The default mock/chat experience is unchanged.

The private stage claims the saved job once, then uses the existing T40 reader
broker to retrieve a pinned sandbox snapshot. The new snapshot adapter checks
the commit and complete recursive tree, rejects links/submodules and existing
write targets omitted from the read scope, verifies file identities and refuses
redacted source bytes. It returns at most twelve selected files after successful
token revocation. It shares the existing bounded read session and request limit.

The complete proposed patch is validated before any generated code executes.
Original tests must be preserved, the regression phase only extends tests, and
the fix cannot change the regression tests. Initial hosted edits are create or
modify only. The trusted host independently rebuilds and compares the manifest.
It runs baseline, regression and final checks in separate credential-free Docker
containers using the existing fixed unittest command and isolation controls.
Baseline/final must succeed, regression must fail with exit code 1, and the
reported test count must not decrease. Collected files must match the exact
expected files, with no artifact error and confirmed container cleanup.

Bounded diff, changed-file hashes/content, logs and check receipts are returned
through private versioned, digest-checked artifacts. The result records
`not_published`; no local commit, GitHub branch, draft PR or publication authority
is created. Future T44/T45 adapters must validate this hosted proof explicitly;
the existing local-worker proof format is not implicitly interchangeable.

The existing exact-template `Ec2Lifecycle` handles launch identity, lost-response
reconciliation and exact owned-host termination. A permanent development launch
intent prevents duplicate delivery from starting another worker. Unknown outcomes
retain the shared slot and full resource reservation. A failed source stage with
no saved manifest can be cancelled without a worker effect. After possible
launch, cancellation/disable/funding expiry does not release the slot until the
trusted transport confirms termination. Malformed host evidence does not prevent
requesting termination. Cleanup and observations remain available with admission
disabled. Only fully checked, current jobs with confirmed host cleanup reach
`awaiting_review`.

Setup must explicitly create a separate `development-control` policy with owner,
funding/operational generations, expiry, pinned image, bounded job duration,
maximum jobs and conservative worker/window reservations. No browser/model route
can create that policy. Reservations remain charged after completion or
cancellation; they are resource accounting, not a claim about an actual AWS bill.
Model accounting and earlier unknown reservations are preserved.

## Remaining work before acceptance

- Add and review scoped runtime factories, deployment configuration and IAM for
  API intent/read/cancel versus private reader/artifact/development stages. The
  controller's runner admission callback must bind the current job and grant.
- Wire the development outbox through the existing relay/queue/durable
  coordinator, without making the API or model principal a worker controller.
- Add owner-facing explicit development submission and saved-result presentation
  to the hosted frontend; T44 still owns publication-plan review and decisions.
- Refresh AWS authentication and funding, review exact infrastructure/code
  artifacts, deploy, and independently verify permissions and version pins.
- Verify the defect/regression/fix workflow with a real hosted job; exercise
  denial, cancellation, interruption, retained reservations and exact host
  cleanup. Local Docker was started and two real container tests passed: the
  baseline/regression/fix/isolation workflow and unexpected-write denial. These
  use a synthetic local source fixture and do not prove hosted GitHub/EC2 access.
- Save authenticated browser evidence and real resource usage before checking
  T43 off. Disable live admission afterward.

New source files affect deterministic runtime packages. Any future deployment
must regenerate/review its code hashes or build the previously approved T42
baseline from its exact commit. The old T42 package approval does not approve a
new package containing this work.

Verification results and remaining gates are recorded in
[the progress receipt](evidence/t43-progress.json).

The final affected suite passed 139 tests, including the 32 focused T43 tests;
the separate GitHub suite passed 75 and the explicit Docker integration passed
two, all without errors or skips. A broader main-suite checkpoint attempted 452
tests with no assertion failures, but is not a strict pass: Windows denied
symlink creation in one existing test and another existing test skipped for that
same missing OS privilege, including outside the sandbox. No test was weakened
or skipped to obtain a passing receipt. The final source-stage changes were
verified by the affected suite; the broader checkpoint preceded those changes.
