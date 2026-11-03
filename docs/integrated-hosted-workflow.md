# T38: integrated hosted workflow design

**Design baseline: 3 November 2026. Status: specified, not implemented or
deployed.** T38 defines the contract for T39–T51. Hosted chat remains mock-only;
this document grants no inference, provisioning, credential migration or write
authorization. The original T01–T37 evidence remains scoped to its recorded
interfaces. See [remaining release tasks](remaining-release-tasks.md).

## Release contract and fixed scope

An authenticated owner selects an explicit **funded live development** mode,
repository and bounded job allowance. Chat can inspect pinned repository context
and propose a scoped patch. A trusted controller validates and checks that patch
in the isolated worker, persists the exact diff and receipts, and offers a live
publication plan. The owner reviews, approves and explicitly executes that plan.
The job then reports a verified sandbox draft PR or an evidence-backed failure.

The first integrated target remains `Dileesha001/personal-dev-agent-sandbox`,
agent account `145305170734`, Sydney `ap-southeast-2`, with the documented
`us-east-1` funding-read exception. Greenfield, Telegram, repository expansion,
merges, deletions, force pushes, arbitrary shell/AWS calls and automatic model
fallback remain excluded. Mock mode stays the default and works without live
connector permission. A model response is never evidence of execution.

The live job grant records exact repository identity, allowed paths/checks,
approved resource envelope, policy/model versions, funding generation and
deadline. Selecting chat mode or asking an ambiguous question does not grant
unbounded worker launches. If scope is unclear, stop for clarification before
spending on development execution. T39 decides the funded envelope; T40 verifies
the identities. The initial model policy may be no looser than the existing
1,024 output tokens/call, 32,768 admission units/job, 100,000/day, one concurrent
active live job and USD 0.02 authorization-window/day controls.

## Architecture decisions

| Boundary | Decision and reason | Implementation gate |
| --- | --- | --- |
| Browser/API | Keep CloudFront, Cognito MFA and Python Lambda behind the existing HTTP API. Requests validate identity, persist intent and return job/plan references; they do not wait for inference or workers. | T41/T44 |
| Orchestration | Use **Lambda Durable Functions on on-demand capacity** for the existing Python controller logic, with bounded stage handlers and existing external worker controllers. Checkpointed code coordinates progress; side-effect authority remains in application records. | T39 cost gate, T41 runtime/SDK wiring |
| Delivery | Keep SQS as a reference delivery mechanism with native Lambda event-source mapping. Add a transactional outbox so a committed job/decision is not lost between database commit and enqueue/start. | T41/T47 |
| Authority | Use versioned DynamoDB records/transactions for live grants, claims, reservations, exact plans, decisions and external dispatch intents. Use a separate live-control table rather than putting these into the conversation SQLite image. | T40/T41/T44/T45 |
| Artifacts | Store bounded private immutable object versions with content digests. Workflow/queue payloads carry IDs and digests only. Existing artifact/runtime buckets remain separate from public assets. | T40/T43 |
| Generated code | Keep the verified disposable EC2 host and Docker isolation policy. Only trusted host code handles checkout/collection and lifecycle; generated code remains in credential-free containers. | T40/T43 |
| Publication | Keep existing create-only publication semantics through a hosted journal adapter and exact worker-proof validator. Replace local OS locks/SQLite authority with hosted conditional records. | T44/T45 |

Keep the durable coordinator's role limited to invoking exact stage functions
and reading coordination references. Credential-bearing read/model, development
and publication handlers run under distinct scoped roles; putting every secret
and capability in one durable function would defeat this separation. Callback
or wait mechanisms are internal; owner review uses the authenticated API only.

Durable Functions is selected because orchestration stays in the existing Python
application, with managed checkpoints and suspended waits that incur no waiting
compute. Step Functions Standard is the visual/ASL alternative, but a separate
workflow language is unnecessary for this code-first controller. A permanently
running controller would add idle compute. No new sandbox technology or always-on
worker is introduced. Revisit this decision if T39 cannot support its
request/checkpoint/storage cost;
do not silently replace it with unbounded polling or deploy before that gate.

AWS documents [durable execution and replay](https://docs.aws.amazon.com/lambda/latest/dg/durable-functions.html),
[SDK checkpoint data and metering](https://docs.aws.amazon.com/lambda/latest/dg/durable-execution-sdk.html)
and [Python 3.14 runtime support](https://docs.aws.amazon.com/lambda/latest/dg/durable-supported-runtimes.html).
T39/T41 must verify regional/account eligibility, lock the SDK, pin a published
deployment version and test its retry/timeout semantics before use. Durable
replay does **not** establish exactly-once Bedrock/GitHub/EC2 effects. Application
intents, approvals and reconciliation remain mandatory after an incomplete step.

### Reference flow

```text
Owner browser -> Cognito/GetUser -> API -> job + grant + outbox (atomic)
                                             |
                            outbox relay -> SQS -> start bounded workflow
                                             |
                  repository context -> limited model -> validated patch
                                             |
                  worker intent -> exact EC2/Docker job -> trusted evidence
                                             |
                   immutable plan -> awaiting owner review (compute stopped)
                                             |
Owner review -> approve -> explicit execute -> single-use dispatch + outbox
                                             |
                   publisher -> remote readback -> verified PR + saved report
```

This is a logical contract, not a deployable workflow implementation. Routes,
record types and workflow names below are proposed interfaces, not present
runtime capabilities. T41/T44/T45 must implement and test them.

## Existing components and required adaptations

| Capability | Existing implementation | Required hosted work |
| --- | --- | --- |
| Owner ingress | `web/cloud_runtime.py`, `web/lambda_api.py`, `web/hosted-auth.js` | Preserve gateway/issuer/client/subject checks, current Cognito token validation, exact origin and no-store responses on every private action. |
| Saved jobs | `web/cloud_jobs.py`, `agent/service.py` | Keep stable request binding/reconnect and cancellation; add distinct live admission/controller path. Current `run_browser_job` remains mock-only. |
| Conversation persistence | `state/cloud.py` / `CloudStateStore` | Keep bounded history; live authority resides outside the compressed snapshot. Reports link to authoritative live records. Capacity failure must be surfaced, never truncate evidence or reset history. |
| Provider/tools | `live/jobs.py`, `live/limits.py`, Bedrock adapter | Extract bounded stages/checkpoints and implement distributed admission equivalent to `UsageLedger`/`LimitedModel`. Current local SQLite ledger is not shared hosted accounting. |
| Repository reads | `github/reader.py` and exact profiles | Use T40 hosted credential provider; enforce immutable repository/base identity and untrusted-context rules. |
| Worker execution | `worker/cloud.py`, `worker/cloud_journal.py`, `deployment/cloud_worker_host.py` | Reuse exact launch/ownership/cleanup checks. The current host accepts bounded Python/unittest manifests; it does not yet provide the full hosted baseline/regression/final Git workflow. |
| Development proof | `worker/development.py`, `worker/recovery.py`, `worker/journal.py` | Port proof validation and journal contracts; no local checkout paths, OS locks or caller-supplied reports can establish hosted authority. |
| Publication | `github/publication_live.py` | Add owner-subject-scoped hosted journal and scoped credential injection; preserve policy/digest/step checks and readback. Do not mix in the independent publication prototype implicitly. |
| AWS tools | `aws/reads.py`, `aws/plans.py`, `aws/plan_store.py` | Port owner review/dispatch storage and dedicated-role binding during T46. No direct model SDK client. |
| Operations/recovery | `live/cloud_admission.py`, `live/operations.py`, `state/backup.py` | Extend kill coverage, restore procedure and backups to new authority records. Existing conversation restore must never restore usage/approval authority. |

Source paths are relative to `personal_dev_agent/`, except explicit `deployment/`
paths. Adapters preserve existing validated semantics; they are not permission
to relax a check that assumes a local OS owner today.

The current mock queue's short initial claim window is not a live multi-stage
lease. T41 must define separate bounded initial-admission, stage-claim and
approval/publication-segment deadlines, without extending an expired live grant.
Existing mock jobs and approvals retain their original semantics.

## Durable records and delivery contract

Use opaque job/plan/action IDs, owner subject from verified server identity and
monotonic record versions. Store secrets outside job state. Treat the live table
and private artifacts as the authority; conversation UI snapshots are projections.

| Logical record | Required binding/invariant |
| --- | --- |
| Request/grant | Owner + stable request ID + payload digest; same ID/different input is rejected. Exact scope, limits, policy/deployment versions and mode are immutable. |
| Live job | Current stage, revision, cancellation generation, active segment, parent conversation and evidence references. Only a conditional expected-state transition may claim work. |
| Global admission | Account/model/region, live-enabled generation, fresh funding, fixed expiry, UTC-day/window counters and active slot. Neither queue delivery nor a workflow execution creates capacity. |
| Provider permit | Exact encoded request digest and call index; reservation committed before dispatch, single-use claim, measured/unknown settlement. Unknown usage remains reserved. |
| Worker action | Payload/image/template binding, child job identity, launch intent, instance identity, receipt/artifact digests and cleanup state. |
| Publication plan | Owner/job, repository IDs, base/tree/head, full patches/diff, check proof, PR content, policy/role bindings, digest/version/round and expiry. |
| Decision/dispatch | Exact plan/round, owner decision/audit and single-use execution intent; no model writer can create an approval or consume it. |
| External step | Expected remote object/operation, intent-before-call state, confirmed receipt or uncertainty; repeated dispatch cannot issue another mutation. |
| Outbox | Job/phase/revision reference created in the transaction establishing the next authorized action; delivery status is not execution authority. |

Use DynamoDB transactions for related conditional state changes: e.g. consume
approval + create publication dispatch + create outbox; or reserve quota + claim
permit + advance call intent. Fold conditions into updates for an item that is
also modified, rather than targeting it twice in one transaction. AWS documents
[transaction atomicity and conflict behavior](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html).
No database transaction includes the external API call, so a crash after intent
can still leave an uncertain remote effect.

Outbox records trigger a scoped relay through the table stream; relay sends an
SQS reference and may safely resend that same reference after lost delivery
acknowledgement. A bounded pending-outbox repair path handles relay failure.
Consumers atomically claim the expected job revision before starting an
execution, with deterministic job/phase/revision naming and a durable start
intent. A lost start response is read/reconciled, not replaced by another job.
Execution names alone are not the permanent retry guard. DLQ replay is an
owner-reviewed reference delivery, never permission to repeat a side effect.

The current compressed conversation image has an 8 MiB raw/300 KiB packed
application cap. Put detailed live receipts/artifacts in bounded separate
records/objects. Fail capacity checks before committing a stage; do not let the
UI report success when the authoritative result cannot be persisted. No restore,
TTL deletion or queue retention expiry may reset unresolved usage, request
tombstones, approvals or publication intents. T50 must define their retention
and recovery consistency together.

## Lifecycle and browser contract

The following names are proposed live states. Existing mock statuses need a
separate mapping; do not reinterpret stored mock plans as live authority.

| Stage | Entry/exit condition | Durable evidence or next state |
| --- | --- | --- |
| `queued` | Authenticated explicit live grant, funding/scope validated, request/outbox committed | Exact request and grant; initial stage claim |
| `inspecting` | Scoped read permit and pinned repository/base | Hashed bounded context, or clarification/blocked result |
| `planning` | Single-use model permit and global reservation | Normalized answer/tool proposals; only offered validated tools |
| `validating` | Patch/path/check plan satisfies grant, worker allowance reserved | Worker action/launch intent and `worker_running` |
| `worker_running` | Exact owned worker identified | Trusted baseline/regression/final receipts and cleanup; failed checks block publication |
| `awaiting_review` | Validated diff/tree/check proof persisted as immutable live plan | No inference or worker runs while waiting; fresh owner decision required |
| `approved` | Owner approves exact unexpired plan/digest/round | Decision only; no remote publication yet |
| `publishing` | Owner explicitly executes; conditional approval consumption + dispatch/outbox committed | Per-step intent/readback for tree, commit, create-only branch and draft PR |
| `completed` | Required receipt chain and remote readback confirmed | Verified PR URL/tree/head, checks, usage and cleanup report |
| `blocked` / `failed` / `cancelled` | Gate refusal, confirmed failure or cancellation handled | Failure evidence and cleanup status; no implied success/retry |
| `interrupted` / `uncertain` | Controller loss or unknown external/usage outcome | Read-only reconciliation required; unresolved authority/reservations retained |

Worker results must be read through the trusted host/collector and validated
against the original pinned files and allowed patch. Model text, worker stdout,
an arbitrary uploaded diff or a generated PR URL cannot establish completion.
Bind artifact version/digest, job/instance identity and immutable runtime/image
proof. Enforce original-test preservation, unexpected-write rejection, required
check outcomes and exact cleanup. Generated code cannot write controller proof.

The API keeps current saved-job reads and adds explicit live submit, real-plan
review/decision, execution and cancel operations in T41/T44. Request bodies may
reference IDs, digests and versions; they cannot supply owner identity, credentials,
role ARN, provider endpoint or replacement publication payload. Poll/reconnect
reads authoritative status/evidence; a stale UI is not a fresh approval.

Keep approve and execute separate, as in the current exact-plan workflow.
Approval lifetime remains 15 minutes; reject/revoke and fresh review rounds are
audited. Execute atomically consumes only the currently approved round and
rechecks cancellation, funding generation, scope and proof. Expiry, base drift
or changed proof invalidates that round. Concurrent execute requests yield one
dispatch. A read-after-decision response loss cannot turn a retry into a new
approval. Direct browser access to orchestration callbacks is forbidden.

End the development workflow segment at `awaiting_review`; persist the plan and
release compute. Approval/execution starts a new publication segment under a
fresh active-time budget and admission check, retaining the same job and all
original daily/window usage. The existing 300-second model-job bound is not
stretched to include a 15-minute human wait. Completed worker cleanup is needed
before releasing active capacity; uncertain actions retain conservative slots
until verified safe. No approval wait holds an EC2 instance or Lambda invocation.

## Credential ownership and action approval

| Principal | Permitted authority | Explicitly excluded |
| --- | --- | --- |
| Owner browser | Own chat/review/cancel/decision/execute through API after current authentication | App key, AWS credentials, artifact-bucket credentials, workflow callback tokens |
| API role | Verify owner, validate bounded inputs, create/read owner records and decisions | Inference, GitHub writes, worker launch, setup-role assumption |
| Workflow/relay roles | Invoke exact stage handlers and route opaque references; record orchestration progress | Reading App key or arbitrary repository content; granting approval |
| Model/read stage | Exact-model invocation via permits; selected repository read-profile tokens | Decision creation, publication/infra writes, worker credentials or arbitrary SDK/shell tools |
| Development controller | Trusted manifest/artifact handling, exact lifecycle role and allowed worker actions | App signing key, publication permissions, arbitrary launch templates |
| Worker host role | Exact required runtime/input reads and bounded job-output writes | Model/GitHub/setup/approval access; access outside its reviewed object scope |
| Generated-code container | Supplied bounded files and allowed checks | Network, IMDS, host mounts, Docker socket, secrets and credential-bearing clients |
| Publication stage | Exact approved plan/proof reads and sandbox write-profile session | Approval creation, merges/deletes/force pushes or permission expansion |
| Operations role | Exact admission disable, owned compute stop and audited restoration controls | Creating publication approval or clearing unknown usage as a shortcut |

T40 must implement scoped hosted secret retrieval and token issuance rather than
placing the Windows vault in a package. Token scopes are checked against the
expected profile; no broad fallback credentials. Short-lived GitHub tokens are
revoked after use; cleanup failure remains visible even if a remote write
succeeded. Secret rotation/revocation is a separate verified owner operation.

Owner approval is required for live job scope/cost authorization, exact draft-PR
publication, and any supported AWS mutation plan. Repository reads and checks
within the recorded job grant do not need repeated approval per tool call.
AWS inspection uses only T30's dedicated read scope; T31's exact retention
increase stays a separate plan, approval and dispatch, never piggybacked onto
publication. Setup/deployment, new model/repository scope and funding changes
remain separate owner decisions. No plan authorizes a paid-plan upgrade.

## Failure, replay and cancellation rules

| Failure window | Required behavior |
| --- | --- |
| Saved job but missing enqueue/start response | Recover outbox/start intent and resend/reconcile only the same reference; no second request/job. |
| Duplicate/out-of-order delivery | Expected-state/revision claim returns saved result or refuses stale work before any call. |
| Admission/quota changed at dispatch | Recheck effective generation, funding, deadline and reservation; deny execution. Record a consumed-but-undispatched permit conservatively until reconciliation proves no call. |
| Inference timeout/crash after intent | Keep full unknown reservation; no automatic second call. Preserve checkpoint and require safe reconciliation/replacement decision. |
| Worker launch response lost | Reconcile exact job/client token/template/stack tags using existing lifecycle logic; never blindly launch again. |
| Worker fails or cleanup uncertain | Retain bounded logs/artifacts and cleanup status; block publication and new conflicting active claims. Terminate only verified owned resources. |
| Approval expired/revoked or proof/base drifted | Refuse the affected publication step; preserve audit. Fresh plan/round needs another owner decision. |
| GitHub POST response lost | Record uncertainty and reconcile exact expected object/ref/unique PR; missing/ambiguous results are not permission to POST again. |
| API/browser session expires | Reject private requests, clear private UI and reauthenticate; saved background work stays bounded by its grant. Session expiry neither approves nor replays work. |
| Cancel/emergency stop during work | Persist cancellation/admission generation first; deny further calls, stop controlled local work and exact workers, retain external uncertainty. Already accepted remote effects may complete. |
| Workflow timeout/abort or persistence failure | Do not infer success/rollback. An independent reconciler/operations observer inspects durable intents and performs exact cleanup; execution termination alone is not cleanup. |
| Restore or deployment rollback | Keep live disabled; reconcile the live ledger/journals/artifacts before enabling. Never restore stale approval authority or reset reservations from a conversation snapshot. |

Set bounded stage, workflow-segment and whole-job deadlines. Mutation and
inference tasks have **no automatic side-effect retries or automatic
redrive**; a handler must consult its durable intent even if invoked again.
Keep external calls inside named bounded durable steps, never at replayed
top level. Disable their retry strategies explicitly. On replay after an
incomplete step, a saved dispatch intent causes reconciliation or uncertainty,
never another call. Completed checkpoints contain only safe reference results.
Read-only observations may have bounded retries within the deadline. A lease
expiring does not prove the old process stopped: a fenced replacement cannot
repeat a claimed external call. Cleanup/cancellation observation remains
available when spending admission is disabled.

Stopping the workflow alone does not stop an already running function or prove
the remote provider stopped billing. T48 must extend T32's kill path to the new
orchestrator/stage identities and preserve a read/reconcile/cleanup path without
new live spend. The fixed latest shutdown remains **13 April 2027 20:43:30 UTC**,
or earlier actual funding/authorization expiry.

## Data, evidence and release gates

Workflow inputs/results, queue messages, execution names and ordinary logs hold
only opaque references, revisions, digests and safe status/error codes. Store
prompts, source, diffs and receipts in owner-protected records/objects, never
public frontend assets or workflow history. A stage loads them only after
checking owner, scope and immutable binding. Redact bounded model/tool output;
restrict signed artifact reads to the current owner/session if introduced.

Emit safe per-stage duration, outcome, measured/reserved usage, unknown-usage
count, cancellation and cleanup status. Admission is not a bill: storage,
orchestration checkpoints, requests, logs, network and retained resources remain
T39 funding inputs. No price or balance is newly verified by T38.

| Gate | Required implementation/verification before hosted live release |
| --- | --- |
| T39 | Current coverage/funding and integrated workload allowance, or recorded stop decision |
| T40 | Scoped controller/worker roles, hosted secrets, revocation and denial evidence |
| T41–T42 | Distributed accounting, stable live requests, bounded model/tool stages and sandbox-only context |
| T43 | Hosted development proof chain and real worker isolation/failure/cleanup checks |
| T44–T45 | Current-owner real-plan UI, exact single-use approval/dispatch and real unique draft-PR reconciliation |
| T46 | Dedicated AWS reads/narrow plan review without arbitrary mutation access |
| T47–T48 | Duplicate/start-loss/restart/uncertainty/cancel tests and expanded emergency/expiry shutdown/restoration |
| T49–T50 | Physical-device acceptance and agreed off-device recovery with authority/usage preservation |
| T51 | Final deployed-version acceptance, funding decision, CI/integration evidence and accurate release documentation |

T38 is complete when this design is reviewable against the actual component
map, decisions, lifecycle, authorization, budgets and failure windows. It does
not claim the later adapters, workflows, tables, roles or UI exist. The current
runtime configuration and deployed templates are unchanged and live hosted
execution remains disabled. Any implementation change to these boundaries must
update this contract and its task acceptance evidence before activation.
