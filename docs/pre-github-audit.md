# Audit before connecting GitHub

Rechecked on 21 October 2026. Scope: all tasks in steps 1–3, T01–T14. Each meets its documented acceptance criteria for the explicit local/offline interfaces. GitHub connection, live models, authentication and hosting remain later work. This review did not make GitHub, cloud or live-model calls; T04 was checked against its recorded assessment, not refreshed against a live account.

| Task | Evidence checked | Result |
| --- | --- | --- |
| T01: configuration/docs | Python 3.14.7, dependency manifest/lock, workspace instructions, mock-only startup and Telegram exclusion | Complete |
| T02: first job specification | Deterministic slug fixture, behavior table, ordered workflow, failure cases and explicit live publication acceptance in `first-agent-job.md` | Specification complete; local rehearsal verified; remote acceptance deferred |
| T03: authorization specification | Exact repository/account boundaries, operation matrix, approval binding/expiry, revocation and uncertain-write reconciliation | Specification complete; current local enforcement tested; live enforcement deferred |
| T04: feasibility | Recorded separate account, initial funding/model-access observations, preliminary estimate, expiry and shutdown margin; later credit-activity record kept distinct | Assessment complete; conditional pilot, with deployment gates still open |
| T05: validated settings | `config.py`, `test_config.py`: scope, types/ranges, immutable settings, clean errors and rejected live flags | Complete |
| T06: provider contract | Contract/mock/fake/disabled adapter and `test_models.py`: strict immutable tool messages, correlation, usage and failures | Complete |
| T07: bounded loop | `loop.py`, `runner.py`, `test_loop.py`: actual simulated dispatch, invalid/out-of-scope denial, budgets, timeouts and cancellation | Complete |
| T08: persistence | State store, service and state/history tests: committed intents, restart, owner boundaries, retries, retention and interruption | Complete |
| T09: approvals | Approval store, CLI and approval tests: exact digest/version, expiry/revocation, configuration changes, atomic single-use claim | Complete for simulations |
| T10: evidence-based results | Receipt/report validation and report tests: model prose cannot claim completion, simulated/uncertain results preserved, safe artifact access | Complete for the implemented execution modes |
| T11: scoped reader | Reader and workspace tests: actual reads, opened-handle/root checks, traversal/link/hardlink refusal, secret exclusions, bounds and redaction | Complete; real Windows symlink checks ran with permission |
| T12: isolated worker | Docker policy plus real integration tests: no host mounts/network/credentials, non-root, resource/output/time limits, cancellation and cleanup | Complete for local Linux Docker execution |
| T13: edit/check operations | Offline Git tests and real Docker tests: exact base/hash/scope, dirty source preservation, 0/1/0 baseline/regression/final checks, safe artifacts, local diff/commit | Complete; publication remains `not_published` |
| T14: cancellation/recovery | Journal/process tests and cross-process Docker tests: stopped descendants, retained partial evidence, owned cleanup, locked live runs, duplicate-request suppression and ownership refusal | Complete through the durable development wrapper |

## Fresh verification

The full offline suite passed **181 tests**, with zero failures, errors or skips, in a Windows UAC run. The complete real Docker suite passed **22 tests**, with zero failures, errors or skips, using image `sha256:cf0a63ebcf8d7dca84ad556ceeb77d05701998812c3ce6c503c7c3224caa702c`. No image rebuild was needed. These runs include approval bypass/replay cases, real filesystem links, generated-code boundary failures, resource exhaustion, controller loss and owned-resource cleanup.

Step 2's combined acceptance flow was also exercised separately: a fake model inspected a repository, proposed a write in the same persisted job, paused for approval, survived reopening, then completed the exact approved simulation once. Both receipts remained, budgets were preserved, and a second resume was rejected. It reported two simulated actions and zero verified real actions.

Saved T13 receipt IDs, changed-file hashes and patch digest were independently recomputed. Saved T14 reports retained confirmed cleanup and zero retry-added events. The [machine-readable audit](evidence/pre-github-audit.json) records suite counts/log digests and the combined step-2 result. The test logs are local under `.setup-temp/pre-github-offline-audit.log` and `.setup-temp/pre-github-docker-audit.log`.

The audit corrected stale T12/T13 pending-work wording and distinguished T04's initial USD 100 observation from the later recorded USD 200 credit balance. It also removed the UTF-8 byte-order mark from the saved T13 JSON so standard UTF-8 JSON readers can parse it; receipt data and hashes were unchanged.

## Boundary at the next step

Steps 1, 2 and 3 are complete within the scopes above. The local worker is invoked separately from chat; raw single-shot worker calls do not inherit the durable wrapper's recovery guarantees. No real GitHub identity/installation, repository reads, remote branch or draft PR has been verified by this audit. **Step 4 starts at T15**, followed by T16–T18; those tasks remain unchecked. The funding assessment remains conditional and must be refreshed before funded execution or deployment.
