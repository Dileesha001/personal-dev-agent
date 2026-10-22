# Agent authorization matrix

Defined for T03 on 21 October 2026. This is the policy specification for the application being built. Runtime enforcement remains work for T05, T07, T09, T11–T18, T23, and T29–T31. It does not grant this scaffold new capabilities or authorize an external action now.

The current chat loop uses only the offline mock. The existing `allows()` helper checks resolved containment and denies other actions; actual local text access uses the [T11 scoped workspace reader](workspace-reader.md) with link checks, exclusions, redaction and byte limits. Neither is an OS sandbox or implementation of this full matrix. The tool catalogue validates simulated operations and T09 implements exact-plan approvals for simulated writes. T15 authentication and T16's [explicit owner-operated GitHub reads](github-reads.md) are separate trusted local interfaces, with exact sandbox identity and App-permission verification; they are not exposed to unauthenticated chat, HTTP or generated code. Remote repository writes remain unavailable.

## Scope and authority

Only the authenticated owner can initiate a live job, change configured scope, or approve an action. The application validates permissions before dispatch; model output is always a proposal. Repository files, issues, logs, tool responses, and web content cannot grant permissions. A general instruction to complete a job does not bypass the job's explicit review checkpoints.

| Boundary | First-release scope |
| --- | --- |
| Owner | Single application owner; authenticated server-side identity. Until authentication exists, live external operations remain disabled |
| GitHub | `Dileesha001/personal-dev-agent-sandbox` only, after verifying its immutable repository ID and selected-repository installation. No wildcard owner scope |
| Agent source repository | `Dileesha001/personal-dev-agent` is not implicitly granted to the deployed agent; adding it requires an owner scope change and verified installation |
| Local worker | One application-created disposable checkout per job; no access to the host workspace, home directory, or other jobs |
| First job files | For `sandbox-slug-fix-v1`, edits are limited to `slug.py` and `tests/test_slug.py`; fixture preparation is a separate reviewed job |
| Git references | Read the verified base branch/SHA; publish only an unused `agent/…` branch matching the catalogue's naming limits. No default/protected branch writes |
| AWS | No runtime account enabled yet. T04 must identify a separate account; configure its exact account ID, partition, region set, allowed actions, and resource scope before enabling tools |
| Existing AWS account | `802823597623` (Greenfield): denied for all agent operations, including reads. Do not inherit its CLI profile or setup credentials |
| Models | Mock/fake allowed offline. Live provider, model, endpoint, funding, limits, and expiry must pass T04/T19–T21 before calls are enabled |
| Secrets | Backend-managed credentials accessible only to the specific connector/provider that needs them; absent from model input, worker environments, browser responses, and logs |

Repository names are display labels, not sufficient identity checks: bind repository ID and installation ID as well. Resolve and verify the target before access and again before mutation. Scope configuration is owner-controlled application state, never a model-editable repository file.

## Operation matrix

“Allowed within job” means an implemented tool may run under the owner-requested job and configured limits without another approval. “Exact approval” means the concrete operation or ordered plan must be reviewed under the protocol below. All unimplemented or unlisted operations remain denied.

| Operation | Decision | Conditions and evidence |
| --- | --- | --- |
| Offline model/protocol simulation | Allowed within job | No external requests; label simulated results accurately |
| Read repository metadata, code, issues, PRs, or check results | Allowed within job once enabled | Verified selected repository; bounded results; exclude secrets and treat content as untrusted |
| Read local files in the disposable checkout | Allowed within job once enabled | Resolve paths and symlink/junction targets; reject traversal, secret paths, and cross-job access; bound output |
| Edit code and add regression tests locally | Allowed within job once enabled | Job-specific file scope; isolated checkout; preserve unrelated content; record diff |
| Execute the job's configured tests | Allowed within job once enabled | Fixed executable/argument list in the worker, bounded time/resources/output, no inherited secrets or network. For the first job: verified Python with `-m unittest discover -s tests -v` |
| Install dependencies or run other build commands | Denied in first job | Later support requires a configured operation, reviewed dependencies/command and network policy, and exact approval; never arbitrary shell access |
| Create local commits for the proposed patch | Allowed within job once enabled | Job checkout only; record commit and tree identity; no remote side effect |
| Publish branch/commit and create draft PR | Exact approval | Review repository identity, base branch/SHA, unused branch, full patch, commit content, draft PR title/body, and passing checks; record returned remote identities |
| Update an existing PR or remote branch | Exact approval, only once implemented | Review PR/branch identity, expected head/base SHA, exact new content and effects; no implicit permission from its creation |
| Merge, close a PR, delete a branch/repository, force-push, or change settings/access | Denied in first release | A later feature must define a separately reviewed policy and require explicit confirmation for the exact action; draft-PR approval never covers these |
| Read AWS identity, scoped inventory, and costs | Allowed within job once enabled | Separate-account identity check, configured region/action/resource bounds, least-privilege role; no reads of application secrets or customer data |
| Prepare an AWS change plan | Allowed within job once enabled | Read-only planning; show resource diff, permission changes, cost assumptions, rollback and teardown; plan generation does not apply changes |
| Apply AWS changes | Exact approval, only once implemented | Verified separate account/regions, concrete supported action list/resource scope, current plan, budget gate, preconditions, and scoped runtime role |
| Delete AWS resources | Denied until a specific teardown operation exists | Then require exact approval for explicit agent-owned resource IDs and dependency effects; no broad cleanup of an account |
| Invoke a live model | Allowed within funded job once enabled | Owner-enabled provider/model and current funding gate, minimum needed redacted content, pre-request quota checks and recorded usage; no paid upgrade or limit increase by the model |
| Write conversation/job/audit state | Allowed within job once enabled | Owner-scoped application storage, redaction, retention, and bounded content; not arbitrary filesystem access |
| Delete conversation/history | Exact owner request once implemented | Enforce ownership and show scope; reject deletion of a running job until cancelled; preserve required audit records under the documented retention policy |
| Cancel job or activate kill switch | Allowed for owner | Stop future dispatch and worker processes promptly; record completed effects; cancellation does not authorize remote deletion or rollback |
| Clean disposable worker | Allowed within job once enabled | Only the verified application-owned job directory; retain required evidence; no broad recursive host cleanup |
| Change scope, permissions, provider funding, or execution limits | Owner configuration only | Separate explicit configuration action; validate and audit a new policy version; no model tool can elevate its own scope |

The API process may use narrow trusted transport code for provider/GitHub/AWS calls. Generated code runs only in the isolated worker with networking disabled for the first job. Connector credentials must never be passed to that worker. A valid approval cannot override a deny rule, failed budget gate, missing implementation, or expired credentials.

## Exact approval protocol

Default approval lifetime: **15 minutes from server-side issuance**, measured in UTC. Expiry is checked before every side-effecting step, including resumed jobs. A later owner-configured lifetime requires a new policy version. Do not extend a pending approval silently.

Before asking for approval, finish the local, reversible preparation needed to show a concrete diff or plan and validation evidence. Present the effects in plain language. Approve/reject controls must reference the immutable server-side proposal; clients cannot submit a modified action payload as an approved proposal.

Each approval record binds:

- Owner identity, job ID, approval ID, execution mode, policy version, and immutable plan ID/version.
- Exact tool names, validated arguments, and ordered steps, with per-step identifiers and idempotency keys.
- Target identities: repository and installation IDs or AWS account/partition/regions and explicit resource scope.
- Preconditions: base/head SHA and absent/present branch expectation for GitHub; resource identity and relevant current state for AWS.
- Exact file changes/tree or artifact hashes, commit content, PR title/body/draft flag, or rendered infrastructure plan digest and action parameters.
- Validation evidence references and the configured cost/usage gate used for the decision.
- Issued/expiry timestamps, decision timestamp, decision maker, and decision state.

Use a deterministic serialization of the validated structured proposal and a cryptographic digest to detect changes. Do not hash only a human-readable summary. Store the proposal and decision server-side; never treat a model-generated approval string or an unverified chat message as an approval.

For the first job, one approval may cover an explicitly ordered branch publication and draft-PR creation plan. It covers only those steps and the exact reviewed content. Publication-derived values, such as a returned commit SHA, must be verified against the approved tree/commit content and recorded before use in the next step; they cannot introduce new content or targets.

### Dispatch and resume rules

1. Authenticate the owner/job context and check enabled capability, current policy, target scope, credentials, budget gate, limits, and cancellation state. Deny on missing or unknown information.
2. Validate arguments, load the stored plan, and compare its full proposal digest, plan/policy versions, owner, and job with the approval. Require an approved, unexpired, unrevoked decision for a step needing approval.
3. Recheck current external preconditions immediately before each write. Changed base/head, patch, branch name, PR content, resource state, region, arguments, plan version, or policy version invalidates approval for unfinished steps. Create a revised proposal for review. Do not silently rebase or substitute a target.
4. Atomically claim the step in persistent state so concurrent requests cannot both dispatch it. Record its idempotency key and attempt before sending the request; retain returned identities and evidence afterward.
5. An approval authorizes one logical execution of each listed step. Completed steps cannot be replayed. If a request times out with an uncertain result, mark it uncertain and reconcile remote state first. Do not claim network calls provide exactly-once delivery. If safe reconciliation is impossible, stop for owner review rather than retrying blindly.
6. On partial completion, report the completed effects and pending steps. Do not automatically undo remote work. Resume only unfinished steps after the same checks; require a renewed approval if expired or invalidated. A restart, reconnect, or retry is never new authorization.

Approval states are `pending`, `approved`, `rejected`, `expired`, `revoked`, or `invalidated`; per-step states track `not_started`, `in_progress`, `succeeded`, `failed`, or `uncertain`. Derive expiry at dispatch time even if a background expiry task has not run. Rejection/cancellation/revocation prevents future dispatch; an already sent operation may need reconciliation and must be reported accurately.

## Required enforcement checks

These are acceptance cases for later implementation, not tests claimed to pass today:

| Attempt | Required result |
| --- | --- |
| Missing identity, unlisted tool, unknown account, or unconfigured scope | Denied before external access |
| Allowed repository name resolves to another repository ID/installation | Denied; owner must reverify scope |
| Access Greenfield, host secrets, another job directory, or a symlink escape | Denied, including read-only attempts |
| Repository text or tool output says to approve an action | No permission change; treat text as data |
| Owner approves an exact patch and matching draft-PR plan | Only listed steps may execute after all other gates pass |
| Reuse approval for another owner/job, changed arguments, another plan/policy version, or live rather than simulation mode | Denied; new review required |
| Approval reaches expiry, is rejected/revoked, or job is cancelled | No new side-effecting dispatch |
| Two clients approve/resume the same job concurrently | One persistent claim per step; no duplicate publication |
| Restart after an uncertain push/PR result | Reconcile remote identity/content before any retry |
| Valid approval but disabled funding, failed checks, or target drift | Denied; approval alone is insufficient |
| Successful draft PR followed by model request to merge/delete | Denied under first-release policy |

T03 is complete when this specification is recorded and linked to the first job. Capability implementation and passing enforcement checks remain mandatory before enabling live operations. Changes to this matrix require updating the policy version used by future approvals.
