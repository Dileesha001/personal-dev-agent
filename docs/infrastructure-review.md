# Infrastructure review and exact approval (T31)

T31 adds a local owner CLI for concrete infrastructure review and one implemented
AWS mutation: **increase retention on the stack-owned API log group**. No AWS
account reads or writes were performed for T31. The hosting template remains
undeployed and T28 remains incomplete. SDK tests use fake credentials and stubbed
AWS responses; there is no claim of live deployment or live mutation acceptance.

## Reviewable plans

`template-plan` compares two explicit bounded JSON templates. The stored plan
contains added/removed/modified resources with full before/after definitions,
separate IAM/policy/KMS changes, changes to top-level sections such as Conditions
and Outputs, baseline/proposed SHA-256 digests, cost implications and rollback
requirements. Secret-bearing documents and NoEcho defaults are refused. Nothing
in template descriptions, metadata or other content is treated as authority.

This is a structural local diff. It does not evaluate intrinsic functions,
conditional effects, live drift, replacement rules or service eligibility.
Replacement and price estimates remain explicitly unverified. Even an approved
template plan cannot execute: stack create/update/delete and change-set
execution have no handlers. A separately authorized deployment requires the T28
runtime, eligibility/pricing gates and a real AWS change-set review.

A [concrete local template review](evidence/t31-template-review.json) compares the
previous committed foundation with the T31 role additions. Its baseline is a
Git artifact, not observed cloud state. It shows the actual resource and
permission definitions that would change if deployed, with unverified costs and
explicit rollback limitations.

`retention-plan` instead binds an exact supported API request: the selected
stack's `ApiLogs` resource, account `145305170734`, Sydney, the exact dedicated
infrastructure role, stack ARN, log group creation time and current retention.
The only allowed target is `/personal-dev-agent/<stack>/api`. Retention must
increase from a supported finite value to another value in
`1, 3, 5, 7, 14, 30, 60, 90` days. Infinite-to-finite and decreases are denied.
The plan displays the exact request parameters and required permissions; the
operation itself changes no IAM policy.

## Approval and dispatch

Plans are stored in an owner-scoped SQLite journal next to existing local state.
Stable request IDs bind immutable payloads. Each review digest also binds its
owner, request ID, unique plan ID, version and policy version. The full stored
proposal is authoritative; apply accepts only an ID and digest, never a
replacement action payload. Approval lasts 15 minutes from storage. Separate
approve/reject/revoke decisions are audited; repeated approval cannot renew an
expired plan. Owner authentication here is the trusted local OS session. These
operations are not exposed as browser endpoints or model tools.

For a retention apply, the controller:

1. Acquires OS-backed controller and plan locks, serializing mutations across
   different plans in the same journal; verifies the stored digest, supported action,
   current policy, owner decision, expiry, fresh cost review and shutdown date.
2. Freezes temporary SDK credentials and requires STS to identify the exact
   `<stack>-infra-review` role in the agent account. Setup, IAM user and Greenfield
   identities cannot dispatch reads or writes to target resources.
3. Uses CloudFormation `DescribeStackResource` to verify `ApiLogs`, its stack ARN,
   type, completed state and exact physical log-group name. A bounded metadata
   query verifies the log-group ARN, creation time and expected retention.
4. Reads the actual Free Tier account plan through the fixed us-east-1 global
   endpoint. Requires the agent account, FREE/ACTIVE plan, positive finite USD
   credits exceeding the reviewed monthly estimate, known unexpired plan and the
   existing 13 April 2027 shutdown deadline.
5. Rechecks resource state. Detected drift invalidates the old approval; restoring
   the old resource state does not reactivate it.
6. Commits a single-use dispatch intent **before** sending the write, then checks
   STS again and revalidates approval, expiry, funding freshness and cost review
   immediately before fixed `PutRetentionPolicy` dispatch.
7. Records the AWS acknowledgement/request ID, reads back the resource, and marks
   completion only when the exact approved post-state is observed.

Known failure, controller loss, cancellation or a lost response after the intent
leaves an uncertain attempt. An uncertain plan is never automatically replayed,
including after restart; the owner must inspect the journal and capture current
state. Acknowledgement evidence is retained even if post-state verification
fails. A completed plan returns its saved receipt without another write.
Revocation stops future dispatch but cannot recall an already sent request.
The final remote read/write race cannot be eliminated by these checks.

The SDK transport has fixed endpoints, explicit frozen credentials, no automatic
retries, 2/4-second connect/read timeouts, bounded raw HTTP responses and a
20-second parent-controlled process lifetime. No shell command or arbitrary AWS
service/action can be supplied to the application. The default browser and T30
read tools remain unchanged.

## Cost, permissions and rollback limits

Increasing log retention can increase storage charges. The owner must supply a
fresh cost-review JSON document containing `monthly_usd` (a nonnegative USD
decimal string with two places), bounded `assumptions`, the exact public
`pricing_source` `https://aws.amazon.com/cloudwatch/pricing/`, `verified_at` as
UTC Unix seconds, and `logs_eligible: true` after checking the account's individual
grant/service coverage. This is an **owner attestation**, not proof from a public
URL or an AWS cost quote. The controller does not invent prices or silently fill
missing eligibility. Cost review expires after 15 minutes; the live funding read
is valid for at most 60 seconds. Quotes and application gates are not hard
infrastructure spending caps. No Cost Explorer calls or paid-plan upgrade exists.

The template adds `InfrastructureRole`, `InfrastructureBoundary` and an output
ARN, separate from setup, API, read and worker roles. It grants only STS identity,
this stack's resource identity, log-group metadata, Free Tier plan state, and
`logs:PutRetentionPolicy` on this stack's API log-group ARN. Resource/region
denials prevent widening. `DescribeLogGroups` requires wildcard resource scope;
the application always supplies the exact approved name prefix and discards
other groups. There is no log-content, secret, model, IAM, role-assumption,
PassRole, deployment, create or delete permission. IAM scopes the write resource;
the numerical increase restriction is enforced by controller code. Only the
exact owner setup role and Lambda service may assume the infrastructure role.
Future stack names must be at most **51 characters** for the named role limit.

No automatic rollback runs. Restoring shorter retention can expire data and is
an unsupported operation requiring separate implementation and approval.
Previously expired/deleted log data is not restored by increasing retention.
An out-of-band retention update introduces CloudFormation drift; update the
reviewed IaC artifact through the separate deployment workflow. Cancellation
does not undo a completed retention change.

## Local CLI

All live commands stay disabled without `--live`; no AWS role or profile is
created by these commands. After separately authorized provisioning and identity
verification, use a short-lived scoped profile outside the repository, assuming
the exact `InfrastructureRoleArn` output from the owner setup session. Never use
setup credentials directly as the dispatched identity.

```powershell
# Local review only; use the reviewed actual stack and role identifiers.
python -m personal_dev_agent.aws.review template-plan --stack STACK --role-arn ROLE_ARN --request-id REVIEW_ID --before baseline.json --after proposed.json
python -m personal_dev_agent.aws.review capture --stack STACK --role-arn ROLE_ARN --profile personal-dev-agent-infra --live
# Save only the returned value object as the local snapshot input.
python -m personal_dev_agent.aws.review retention-plan --stack STACK --role-arn ROLE_ARN --request-id REVIEW_ID --snapshot snapshot.json --days 14 --cost-review cost-review.json
python -m personal_dev_agent.aws.review show --plan-id PLAN_ID
python -m personal_dev_agent.aws.review approve --plan-id PLAN_ID --digest EXACT_REVIEW_DIGEST
python -m personal_dev_agent.aws.review apply --plan-id PLAN_ID --digest EXACT_REVIEW_DIGEST --profile personal-dev-agent-infra --live
python -m personal_dev_agent.aws.review revoke --plan-id PLAN_ID --digest EXACT_REVIEW_DIGEST
```

Use the existing `.venv` Python in this repository. `--workspace` selects the
trusted local workspace/state location; input JSON files are explicit owner
inputs, never model-selected paths. `capture` reads metadata only. Apply retrieves
the stored scope rather than accepting new account/region/resource arguments.

## Verification

The offline tests cover resource/policy/section diffs, secret rejection, exact
approval, ownership isolation, stable retries, policy/digest tampering, expiry,
rejection/revocation, resource drift invalidation, funding/quote/shutdown gates,
concurrency, uncertain outcomes and successful single-use receipts. SDK Stubber
tests use fake credentials to verify actual request shapes, frozen credentials,
fixed endpoints, ownership/funding checks, final identity/approval guards and
safe errors without retries. No live role assumption, funding refresh, retention
change or hosted acceptance was performed. See [verification evidence](evidence/t31-infrastructure-review.json).

References: [PutRetentionPolicy](https://docs.aws.amazon.com/AmazonCloudWatchLogs/latest/APIReference/API_PutRetentionPolicy.html),
[DescribeStackResource](https://docs.aws.amazon.com/AWSCloudFormation/latest/APIReference/API_DescribeStackResource.html),
[CloudWatch Logs IAM actions](https://docs.aws.amazon.com/service-authorization/latest/reference/list_logs.html).
