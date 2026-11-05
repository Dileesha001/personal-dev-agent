# Remaining product release tasks

Created **3 November 2026**. The original T01–T37 checklist is complete for its
documented scopes. These follow-on tasks close the gap between the verified
owner-operated interfaces and a usable hosted developer agent.

**Target:** from an authenticated PC or phone browser, the owner can ask the
agent to inspect the selected repository, implement and test a change in an
isolated worker, review the exact proposed change, and approve a real draft PR.
The same interface exposes scoped AWS inspection and the existing narrow
infrastructure review capability. Work remains bounded by funding, permissions,
cancellation and recovery controls.

This list is a plan, not authorization to provision resources, invoke paid
services, expand repository access, upgrade the AWS plan or delete owner data.
Reuse the existing controls and evidence rather than rebuilding completed work.
Keep the separate agent account, selected sandbox, zero-out-of-pocket constraint,
Greenfield exclusion and fixed shutdown deadline.

## 1. Establish the hosted release boundary

- [x] **T38 — Define the integrated hosted workflow.** Document how authenticated
  chat, live orchestration, repository context, worker jobs, exact approval and
  publication connect. Decide the durable controller/queue/state boundaries,
  credential ownership and which operations require owner approval.
  **Acceptance:** one reviewable design maps the entire browser-to-draft-PR
  lifecycle, permissions, limits and failure states to existing components;
  automatic hosted execution stays disabled until its gates pass.
  **Completed:** [integrated hosted workflow design](integrated-hosted-workflow.md)
  specifies the code-first durable controller, queue/outbox and separate live
  authority records, exact owner approvals, credential isolation, limits,
  uncertainty/recovery rules and T39–T51 activation gates. Documentation-only;
  [verification receipt](evidence/t38-design-verification.json).

- [x] **T39 — Verify actual costs and the funding decision.** Reconcile available
  billing evidence, current credits/expiry and service/model coverage; estimate
  the integrated workload, retained storage and recovery storage. Decide what
  happens when funding ends. Use approved data sources; do not enable paid
  billing APIs or a paid plan as part of this task without separate approval.
  **Acceptance:** dated funding/cost evidence, workload allowance and a clear
  continue-or-stop decision. If zero out-of-pocket operation cannot be supported,
  keep the hosted live release blocked and preserve a local/offline option.
  **Completed 4 November 2026; bounded Free-plan pilot GO.** Available
  account charges and credit offsets are reconciled in the
  [funding decision](funding-decision.md) and
  [closure receipt](evidence/t39-funding-closure.json). Current reads confirm
  FREE/ACTIVE and USD 199.97 credits. October/November charges round to a net
  USD 0.00; November is estimated, not a final invoice. Bedrock token quantities
  match T35, while its unknown-call reservation remains intact.
  The owner approved USD 12.89/month and up to USD 0.04 for billing queries;
  three queries were used with USD 0.03 conservatively reserved. Coverage is
  based on the active Free-plan contract and observed offsets, not unread
  individual promotional-grant terms. [Original cost model](evidence/t39-cost-model.json)
  remains a dated estimate with an unvalidated overhead reserve. No plan upgrade,
  enrollment, permission change or automatic hosted live activation occurred.

- [x] **T40 — Provide scoped hosted connector credentials.** Establish how the
  trusted hosted controller obtains temporary Bedrock, GitHub and AWS-tool
  credentials. The current Windows DPAPI App vault cannot simply be copied into
  a cloud worker. Scope secret access and service roles, and define rotation,
  revocation and compromise recovery.
  **Acceptance:** the exact controller can access only its approved credentials;
  browser assets, model input, logs and generated-code workers cannot retrieve
  them. Real revocation/denial is verified within an approved test scope.
  **Completed 4 November 2026:** [scoped hosted credentials](hosted-credentials.md)
  defines pinned secret versions, separate bounded execution roles, downscoped
  GitHub tokens and rotation/recovery. Actual Lambda-role probes verified broker
  access, token and session revocation, and model/AWS-read secret denials;
  [live receipt](evidence/t40-live-credentials.json) confirms exact probe cleanup.
  [Template validation](evidence/t40-template-validation.json) and
  [deployment readback](evidence/t40-deployed-readback.json) passed. Hosted live
  chat was disabled at T40 closure; see the subsequent T41 result below.
  [Completion receipt](evidence/t40-completion.json): 482 strict offline tests,
  no failures, errors or skips.

## 2. Connect the existing capabilities to hosted jobs

- [x] **T41 — Connect the live model to persisted hosted chat.** Route explicitly
  enabled jobs through the approved adapter and durable usage admission. Share
  effective quotas across hosted instances; a local SQLite ledger per instance
  is not a global limit. Preserve mock mode as the safe default.
  **Acceptance:** one browser job gets a real model response with measured or
  conservatively reserved usage. Concurrent requests, stale funding, disabled
  admission, cancellation and restart cannot bypass limits or duplicate calls.
  **Completed 5 November 2026:** [persisted hosted live text chat](hosted-model-admission.md)
  connects owner-bound API submission, transactional outbox, durable coordinator
  and a separate bounded model stage. The owner-assisted real browser job saved
  a model reply with one permit; an independent service test also completed.
  Native DynamoDB race/cancel/uncertainty checks and duplicate-delivery readback
  passed. Two calls conservatively reserved/measured USD 0.001528. Live admission
  is disabled after verification, mock remains the default, and T42-T51 remain
  open. [Completion and evidence](evidence/t41-completion.json).

- [ ] **T42 — Connect scoped GitHub reads to hosted chat.** Let live jobs inspect
  only approved repository/code/issue/PR context using the existing identity,
  pinned-commit, redaction, size and deadline checks. Treat repository text as
  untrusted input.
  **Acceptance:** browser inspection returns evidence tied to the exact sandbox
  and commit; excluded-repository access, scope drift and injection-driven
  attempts to expand tools or permissions fail closed.

- [ ] **T43 — Connect model proposals to isolated development jobs.** Convert a
  proposed change into a durable job with explicit base, read/write scope,
  patches and checks. Dispatch through the existing isolated worker/controller
  and return bounded diffs, logs and cleanup receipts to the browser.
  **Acceptance:** a hosted job reproduces the sandbox defect, applies the fix
  and passes the required checks. Failed tests or uncertain cleanup prevent
  publication; generated code gets no controller credentials or host access.
  **In progress:** [hosted development foundation](hosted-development-jobs.md)
  adds owner-bound durable intent/resource reservations, pinned multi-file reads,
  validated patch manifests, independent baseline/regression/final checks,
  versioned artifacts and cleanup-gated results. Production runtime/outbox/UI
  wiring, scoped deployment and real container/hosted acceptance remain open;
  [progress receipt](evidence/t43-progress.json). T43 is not checked off.

- [ ] **T44 — Add browser review for real changes.** Extend the current simulated
  review screen to show actual worker diffs, checks, repository/base/head,
  publication text, digest, expiry and limitations. Bind the decision to the
  authenticated owner and exact persisted live plan.
  **Acceptance:** approve/reject/revoke work for a real proposal. Changed plans,
  expired sessions/approvals, cross-owner access and approval replay cannot
  authorize execution. The model cannot approve its own proposal.

- [ ] **T45 — Connect approved draft-PR publication.** Invoke the existing scoped
  publisher from the trusted hosted controller only after exact live approval.
  Show the verified branch, commit, draft-PR URL and receipts in the saved job.
  **Acceptance:** one owner-approved browser workflow creates exactly one
  matching sandbox draft PR. Lost responses, duplicate delivery and restart
  reconcile without duplicate writes. Merge, delete and force push remain
  unavailable.

- [ ] **T46 — Connect scoped AWS inspection and plan review.** Expose the existing
  T30 read tools and T31 narrow retention-plan workflow through the authenticated
  hosted controller and browser review. Verify their real dedicated-role scope;
  do not turn setup credentials or arbitrary AWS actions into model tools.
  **Acceptance:** the owner can inspect selected agent-account resources and
  review the supported exact plan. Unapproved writes, foreign accounts/stacks,
  ownership drift and replay are denied. Any live mutation test needs its own
  reviewed plan; unavailable operations are clearly labeled.

## 3. Make the integrated service reliable and recoverable

- [ ] **T47 — Verify integrated interruption and recovery.** Exercise disconnect,
  controller/consumer restart, duplicate queue delivery, worker failure, lost
  provider/publication responses and cancellation throughout the full workflow.
  **Acceptance:** reconnect shows the same saved job and retained evidence;
  uncertain model usage stays reserved, uncertain external writes are reconciled
  without replay, and exact owned workers are cleaned. No restart revives an
  expired approval or silently starts another job.

- [ ] **T48 — Extend operational controls to hosted live execution.** Connect
  admission/health reporting, usage accounting, redacted logs, failure alerts
  and emergency/expiry shutdown to the integrated controller and active workers.
  Reuse the deployed T32 controls and verify their expanded coverage.
  **Acceptance:** a controlled disable stops new live dispatch and active
  controlled work, reports any in-flight uncertainty and confirms worker cleanup.
  Restoration needs fresh funding and exact configuration/generation checks;
  retained-resource charges and billing limits remain explicit.

- [ ] **T49 — Test real PC and phone use.** Run the hosted HTTPS workflow on a
  physical phone, including Safari where applicable, and a desktop browser.
  Cover MFA/login, long diffs, approval, cancellation, reconnect, backgrounding,
  session expiry and slow/unreliable connections.
  **Acceptance:** the full approved sandbox workflow is usable on the recorded
  real devices, with readable evidence and safe retry/approval behavior. Save
  device/browser results; emulated viewports alone do not complete this task.

- [ ] **T50 — Establish off-device recovery.** Define the required recovery point
  and recovery time, then create a protected backup/key-recovery arrangement
  that survives losing the current PC/Windows account. Inventory conversations,
  operational journals, deployment references and separate credential/MFA
  recovery responsibilities. Never restore stale usage or approval authority.
  **Acceptance:** restore the agreed data into an isolated replacement environment
  from the off-device copy without relying solely on the original DPAPI context.
  Verify owner access, non-replay behavior, retained reservations and cleanup;
  document any data/identity that requires a separate recovery procedure.

## 4. Verify and declare the hosted release

- [ ] **T51 — Run final hosted acceptance and update release status.** Repeat
  repository inspection and the live-model fix-to-draft-PR job entirely through
  authenticated hosted browser access. Include rejection, revocation, session
  expiry, exhausted quota, funding expiry, cancellation, failed checks and
  interrupted publication. Run appropriate offline/CI and real integration
  checks against the final implementation.
  **Acceptance:** dated evidence binds the deployed version, real-device results,
  funding decision, permissions, accounting, cleanup and successful workflow.
  Update the operating guide, README and roadmap to match those results. Declare
  only the verified release scope; if a required gate fails, leave release blocked.

## Execution order

Start with **T38–T40**, then **T41–T46**. Verify the integrated recovery and
operational paths in **T47–T48**, complete device/recovery acceptance in
**T49–T50**, and finish with **T51**. Funding verification stays a recurring gate
throughout; no task extends the existing shutdown deadline automatically.

## Optional future features

These are not required to close the release gaps above:

- Installable PWA behavior or a native mobile app.
- Additional model providers or repositories, each with new scope and funding checks.
- Broader AWS mutations, merges, deletion or force push, each requiring a new
  permission design, explicit authorization and separate verification.

Baseline references: [original checklist](task-list.md),
[operating guide](operating-guide.md), [roadmap](development-roadmap.md),
[T35 acceptance](acceptance-jobs.md) and [T36 recovery](recovery-and-teardown.md).
