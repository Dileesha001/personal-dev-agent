# Local approval workflow

T09 implements exact-plan review, approve/reject/revoke decisions, and a single-use resume path for the offline simulator. It grants no live GitHub, AWS, filesystem-edit or model privileges. All live feature flags remain disabled. Browser review screens are T26; this workflow is available through the local CLI and trusted `AgentService` API.

## Rehearse an approval

From the repository root in PowerShell, configure one simulated repository and create a proposal:

```powershell
$env:AGENT_REPOSITORIES = 'owner/sandbox'
.\.venv\Scripts\python.exe -m personal_dev_agent --demo-proposal --request-id approval-demo-001
```

The demo uses `FakeResponsesModel`, records a job with `approval_required`, and prints its pending approval ID. It makes no external request. A retry with the same request ID returns that job. Copy the approval ID, review it, then use the exact digest and version printed by review:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --review-approval <approval-id>
.\.venv\Scripts\python.exe -m personal_dev_agent --approve <approval-id> --plan-digest <sha256> --plan-version 1
.\.venv\Scripts\python.exe -m personal_dev_agent --resume-approved <approval-id>
```

Review displays the exact tool name and JSON arguments, repository/branch/title, owner and job, allowed operations and repositories, policy version, simulation mode, limits, remaining execution time, digest, expiry, and decision history. The effect is a simulation receipt: **no branch, commit or PR is created**. Approval and dispatch are separate commands.

Use `--reject` instead of `--approve` to decline a pending plan. Use `--revoke` with the same bindings to revoke a pending or approved plan before dispatch. Both record a durable decision. Decisions cannot be changed back into approval; submit a new proposal if needed. Replace all placeholders above with saved values. Normal chat continues to offer no tools.

## Authorization at dispatch

The application stores the complete proposal before review. SHA-256 binds canonical JSON including the arguments, scope, owner/job, mode, policy version, plan version and remaining execution budget. Decisions require the reviewed digest and integer version; they accept no replacement action arguments.

Before approving and again before dispatch, the server verifies ownership, canonical digest and bindings, proposal/journal consistency, catalogue operation, argument schema, repository and branch restrictions, current configuration, budget and unused tool state. Approvals expire **15 minutes after proposal creation**, including when already approved; approval does not extend that deadline. Changes to configured repositories, provider/model or execution limits invalidate the old approval permanently. Altered/redacted arguments or unsupported older proposals require a new proposal.

An immediate SQLite transaction checks the approval and claims the exact step, changes its journal to `in_progress`, claims the job lease and records `dispatch_claimed`. This commit is the authorization point immediately before sending the action. Competing resumes lose the claim; repeated requests cannot execute it again. Rejection, revocation, expiry and cancellation before claim prevent dispatch. A claim already in progress cannot be revoked or undone.

Resume accepts only an approval ID and optional internal cancellation event. It constructs the built-in `FakeConnector`; callers cannot supply a connector, model, tool name or arguments. It dispatches the one stored step, records its result and generates a deterministic simulation receipt without another model call. Any later proposals in the original model batch are denied without execution. The proposal already consumed a tool attempt; resuming it does not reset tool/token counters. Waiting for review does not consume execution time; the remaining active execution budget excludes time already spent before the pause, and catalogue/tool deadlines still apply.

Timeout, cancellation after claim, process interruption or missing results leave the attempt uncertain. Recovery does not retry it. A new proposal is deliberate new work and requires its own review. SQLite v1 databases migrate transactionally to v2 with a cascading decision-audit table; existing conversations and plans are preserved. Proposals missing the new review/budget bindings cannot execute.

## Boundaries and verification

The local owner comes from trusted application configuration, not model output or a request body. SQLite is plaintext and assumes a trusted host; a user who can rewrite the database or application code is outside this boundary. Authentication and hosted authorization remain T23/T24. Real repository IDs, installation permissions, revisions, diffs and external idempotency/reconciliation must be implemented and rechecked in T15–T18 before live writes can be enabled. Simulator approval does not satisfy those future checks.

Offline tests cover exact review and dispatch, owner isolation, mismatched digests/versions, rejection/revocation, expiry, scope/limit drift, redacted/tampered proposals, concurrent claims, durable intent before dispatch, interruption/timeout without replay, cancellation, batch boundaries, migration, CLI decisions, and audit deletion with history.
