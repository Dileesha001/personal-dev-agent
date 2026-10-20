# Agent completion checklist

Reviewed against the repository on 21 October 2026. Check items only after their acceptance criteria are met. This is a work plan; it does not authorize paid services or deployment.

## Release target

A single-owner developer agent usable from a PC or phone through authenticated browser chat. It can inspect selected GitHub repositories, implement a change in an isolated worker, run relevant checks, and prepare a draft PR with evidence. It can inspect the separate agent AWS account and propose infrastructure changes; mutations require an approved plan. Keep the existing Greenfield account untouched, exclude Telegram, and preserve the zero-out-of-pocket constraint.

## Existing foundation

- [x] Python project and reproducible dependency manifest.
- [x] Offline mock replies through CLI and local browser chat.
- [x] Responsive preview with request validation and basic browser security headers.
- [x] Workspace-read policy helper with denied writes by default.
- [x] Simulated repository inspection and draft-PR tool catalogue with argument validation.
- [x] Initial boundary and web tests.

These are foundations, not a working autonomous agent. Chat uses the shared provider contract and persists local jobs; `FakeResponsesModel` supports bounded offline tool tests, and `ResponsesModel` remains disabled. `FakeConnector` performs no real operations. SQLite history, dispatch journaling, retention, interrupted-record recovery, exact approval decisions and one-time simulated resume are implemented. A real executor, authentication, and agent cloud infrastructure remain pending. The suite now contains 95 tests.

## 1. Establish scope and release gates

- [x] **T01 — Reconcile project configuration and documentation.** Updated workspace/environment paths, removed Telegram setup instructions, documented the unwired optional model adapter and its configuration, verified Python 3.14.7 in the current `.venv`, and recorded all 6 baseline tests passing on 21 October 2026.
- [x] **T02 — Define the first end-to-end job.** Defined [the sandbox slug-fix job](first-agent-job.md) with a deterministic fixture, expected behavior, execution sequence, required evidence, failure cases, and live acceptance criteria. Specification completed on 21 October 2026; execution remains pending later tasks.
- [x] **T03 — Define the authorization matrix.** Defined [scope, operation permissions, and exact approvals](authorization-matrix.md), including a 15-minute expiry, immutable plan/policy bindings, dispatch checks, revocation, and safe recovery of uncertain writes. Specification completed on 21 October 2026; runtime enforcement remains pending implementation tasks.
- [x] **T04 — Verify hosting and model feasibility.** [Assessment completed](hosting-feasibility.md) on 21 October 2026: verified account `145305170734`, active Free plan, USD 100 credits, Sydney model access, and plan expiry on 20 April 2027. Preliminary light-use estimate USD 5.83/month includes an unvalidated USD 5 other-services reserve; disable/teardown deadline 13 April 2027. Conditional pilot only; final service eligibility, grant coverage, detailed deployment pricing, and execution controls remain launch gates. No resources or live model calls created.

Acceptance: the intended job, permission rules, account scope, and cost constraints are explicit and reviewable.

## 2. Build the local agent core

- [x] **T05 — Introduce validated configuration.** Implemented immutable central settings for provider/model, exact repository scope, resolved workspace, bounded execution limits, and disabled live/mutation/worker flags. CLI/server startup and the legacy adapter validate configuration without exposing supplied values. See [configuration and remaining enforcement](configuration.md); execution/usage limits are enforced in later tasks, not claimed as an implemented executor here.
- [x] **T06 — Implement a provider contract.** Added immutable messages, tool definitions/calls, requests, usage, final answers, response states, and safe provider errors. Mock/fake adapters share the interface; CLI/browser chat uses normalized mock replies. Offline round-trip and failure tests pass; all 30 tests passed on 21 October 2026. See [contract and remaining integration](provider-contract.md); live transport and automatic tool execution remain disabled.
- [x] **T07 — Implement the bounded tool loop.** Added [automatic offline orchestration](tool-loop.md), offered-tool/argument/scope validation, correlated results, conservative token and iteration/tool/failure limits, stoppable model/tool calls, cancellation, and whole-job deadlines. Write proposals stop for future approval handling. All 51 tests passed on 21 October 2026; no live connectors, persistence, or generated-code sandbox enabled.
- [x] **T08 — Implement job state and persistence.** Added owner-scoped SQLite conversations/messages/jobs, committed dispatch journal, versioned plans and pending approval records, lease-based interrupted recovery without automatic replay, stable-request retry guards, CLI/HTTP history and deletion, redaction, and configurable 30-day inactive retention. All 72 tests passed on 21 October 2026. See [persistence and recovery](persistence.md); approval decisions/resume remain T09 work.
- [x] **T09 — Add the approval workflow.** Added [exact-plan CLI review and decisions](approvals.md), digest/version bindings, durable approve/reject/revoke audit, 15-minute expiry, scope/limit invalidation, redaction checks, and transactional single-use dispatch of the stored simulation. Resume preserves budgets, closes unapproved batch proposals without executing them, and never retries uncertain attempts. Verified offline on 21 October 2026 with 95 passing tests; live writes remain disabled and browser review screens remain T26 work.
- [ ] **T10 — Make results evidence-based.** Separate completed, proposed, failed, and blocked work. Link tool evidence, check output, changed files, and PR identifiers; never report a simulation or unexecuted plan as a completed action.

Acceptance: a fake model can complete a persisted multi-step job, pause for approval, resume safely, and terminate within configured limits with no external calls.

## 3. Add isolated development execution

- [ ] **T11 — Build a scoped workspace reader.** Enforce resolved path boundaries, including symlinks/junctions and traversal; bound file size and output, and exclude secrets and runtime data.
- [ ] **T12 — Implement an isolated worker.** Run generated code outside the credential-bearing API process, with disposable workspaces, resource/time limits, restricted network access, and cleanup. Document the actual isolation mechanism; the policy helper alone is insufficient.
- [ ] **T13 — Add controlled edit and test operations.** Create per-job checkouts/branches, apply patches, run permitted checks, and collect diffs and logs. Preserve unrelated work and prevent access to host files or credentials.
- [ ] **T14 — Handle cancellation and recovery.** Stop running child processes, retain useful evidence, clean abandoned workspaces, and prevent duplicate execution when requests are retried.

Acceptance: a sandbox code change and its tests run inside the worker; attempted host-file, credential, and out-of-scope access fail.

## 4. Connect GitHub

- [ ] **T15 — Configure selected-repository authentication.** Set up the GitHub App described in the roadmap, store its credentials on the backend, and request only permissions needed by implemented operations. Verify the sandbox repository and installation scope.
- [ ] **T16 — Replace simulated repository reads.** Read repository metadata, files, branches, issues, and PR context within the allowlist. Handle pagination, rate limits, revoked access, and private-repository errors.
- [ ] **T17 — Implement branch, commit, and draft-PR operations.** Publish reviewed worker changes to an agent branch and create a draft PR containing the change summary and validation evidence. Make retries safe and retain returned URLs.
- [ ] **T18 — Enforce repository write boundaries.** Recheck target repository, base/head revision, diff, and approval immediately before a write. Require explicit confirmation for merges/deletions; leave these operations unavailable until implemented and tested.

Acceptance: the first end-to-end job produces a real sandbox draft PR with a correct diff and checks, and cannot write to an unselected repository.

## 5. Enable a live model within the budget

- [ ] **T19 — Select and verify an eligible provider/model.** Verify current availability, regional support where relevant, tool-calling behavior, pricing, and funding against T04. Keep the provider replaceable and preserve offline mode.
- [ ] **T20 — Wire the approved live adapter into the core.** Implement transport through the shared provider contract; handle authentication failures, timeouts, response limits, incomplete responses, and usage accounting. Implement the disabled Responses placeholder if that provider is selected.
- [ ] **T21 — Enforce usage limits.** Bound per-call output, job tokens, concurrency, daily usage, and tool iterations; check limits before requests and record actual usage afterward. Include an execution kill switch and expiry shutdown. Do not present app quotas or budget alerts as a hard infrastructure spending cap.
- [ ] **T22 — Evaluate real coding jobs.** Run a small, explicitly funded evaluation covering repository inspection, a code fix, tool failure, ambiguous requests, and malicious instructions in repository content. Record quality, usage, and remaining limitations.

Acceptance: an approved live model completes the sandbox job within measured limits; missing funding, expired eligibility, or disabled access prevents live execution.

## 6. Deliver authenticated browser access

- [ ] **T23 — Implement owner authentication.** Protect every conversation, job, approval, and connector endpoint; enforce ownership server-side and test login, logout, session expiry, and unauthorized requests.
- [ ] **T24 — Adapt the preview into a deployable API.** Preserve validation and security headers while adding authenticated routing, body/time limits, appropriate origin protection, and structured errors. Keep the loopback preview server local.
- [ ] **T25 — Connect chat to persisted jobs.** Show conversation history, current job state, progress, tool evidence, errors, cancellation, and reconnect behavior without submitting duplicate jobs.
- [ ] **T26 — Add action review screens.** Present proposed file changes and external actions, exact targets, validation results, and approve/reject controls. Make simulated/offline operation clearly visible.
- [ ] **T27 — Verify phone and desktop usability.** Check narrow screens, keyboard navigation, focus, readable diffs/logs, loading states, and session expiry. Keep installable PWA support outside the first release unless it becomes necessary.

Acceptance: only the owner can access or approve jobs, and the full sandbox workflow works from both a PC and phone over authenticated HTTPS.

## 7. Add scoped AWS capabilities and hosting

- [ ] **T28 — Create infrastructure as code after T04 passes.** Implement the roadmap's frontend, on-demand API, authentication, conversation storage, and worker integration using verified account terms. Include deployment outputs and resource teardown.
- [ ] **T29 — Separate setup, runtime, and worker permissions.** Use a scoped runtime role rather than the setup administrator. Keep secrets out of source, frontend assets, model context, and worker environments; define rotation and revocation procedures.
- [ ] **T30 — Add read-only AWS tools.** Start with explicitly scoped identity, inventory, and cost reads in the separate agent account. Verify account/region before dispatch and reject the existing Greenfield account.
- [ ] **T31 — Add infrastructure plan review.** Produce a concrete resource diff, permission changes, cost implications, and rollback steps. Enable only individually implemented mutations with an approved current plan and account recheck; provide no unrestricted AWS or shell tool.
- [ ] **T32 — Add operational controls.** Record redacted job/audit logs, failures, model usage, and resource usage. Verify notifications, expiry shutdown, emergency disable, and cleanup. Document costs the application cannot itself cap.

Acceptance: a reproducible deployment runs in the verified separate account; access and budget controls work, and teardown removes the resources it creates. AWS writes remain disabled until their own checks pass.

## 8. Validate and release

- [ ] **T33 — Add meaningful automated coverage.** Cover loop limits, invalid tool calls, approval bypass/replay, persistence recovery, worker isolation, connector authorization, duplicate writes, provider failures, and secret redaction. Keep normal tests offline.
- [ ] **T34 — Add continuous integration.** Run the baseline and new checks on PRs with no live credentials; pin required dependencies and document any separately authorized integration checks.
- [ ] **T35 — Run acceptance jobs.** Complete repository inspection and bug-fix-to-draft-PR workflows; verify owner rejection, cancellation, worker failure, revoked credentials, expired sessions, exhausted quota, and credit-expiry shutdown. Save evidence of results.
- [ ] **T36 — Test recovery and teardown.** Verify conversation backup/restore, interrupted-job recovery, credential revocation, worker cleanup, rollback, and removal of deployed resources.
- [ ] **T37 — Finish the operating guide.** Document setup, local use, deployment, permission scope, provider switching, costs, troubleshooting, restore, shutdown, and known limitations. Update the README and roadmap to match verified behavior.

Release is complete when the real sandbox workflow passes, owner-only access and execution boundaries are verified, recovery works, and hosting/model usage fits the verified budget. If the budget gate fails, record the hosted release as blocked rather than claiming a fully hosted agent is complete.

## Suggested execution order

1. T01–T04: establish the scope and budget gates.
2. T05–T14: finish and verify the local offline execution path.
3. T15–T18: complete the real GitHub sandbox workflow.
4. T19–T22: enable and evaluate a funded live model.
5. T23–T27: complete authenticated browser workflows.
6. T28–T32: provision eligible hosting and add scoped AWS operations.
7. T33–T37: finish release validation and operations documentation. Add tests alongside each earlier implementation task.

T23–T26 can be developed locally before cloud eligibility is confirmed. No provisioning or paid model calls should be needed to complete the offline core.
