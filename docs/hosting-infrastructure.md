# T28 deployed hosting infrastructure

The deployed application provides owner-only HTTPS login with MFA, saved offline
browser jobs, conditional durable state/dispatch and an explicit isolated cloud
worker controller. All five production stacks are healthy in the verified agent
account. See [hosted jobs](hosted-browser-jobs.md), [worker integration](cloud-worker.md),
[operational controls](operational-controls.md) and [deployment/teardown](deployment-and-teardown.md).

Owner browser login, logout/MFA sign-in and saved-reply reconnect passed. Real
EC2/Docker isolation, unittest/artifact return, active cancellation and instance,
disk/interface cleanup passed. Shared shutdown and recovery passed. Empty
application/worker clones use the same templates for retained-resource teardown
verification; their exact plans and receipts are recorded under `docs/evidence`.
The production conversation store and owner pool remain intact.
[T35](acceptance-jobs.md) verified the separate live-model-to-draft-PR workflow;
[T36](recovery-and-teardown.md) verified owner conversation backup/restore and
disposable recovery-stack removal. The hosted consumer uses the offline mock;
the cloud worker is an explicit owner interface rather than an automatic chat tool.

## Historical foundation baseline: 29 October 2026

The original foundation template and historical verification notes below are
distinct from the subsequently deployed application and worker templates. Any
local-only/pending statements in this baseline describe that original snapshot.

## Reviewable assets

Live follow-up: [hosted owner login](hosted-login.md) passed owner browser
acceptance with logout and MFA reauthentication. The [saved offline browser job
service](hosted-browser-jobs.md) is also deployed; real state/queue/consumer
acceptance and owner browser reconnect acceptance passed.
The original foundation below has not been deployed as a separate stack.

The [cloud state and dispatch components](cloud-state-and-dispatch.md) now provide
a bounded versioned DynamoDB snapshot adapter and reference-only queue
controller and are wired into the deployed job stack linked above.

`deployment/hosting.py` deterministically generates
`deployment/hosting.foundation.json`, a plain CloudFormation template. It defines
a private encrypted versioned static bucket, signed CloudFront origin access,
disabled HTTPS distribution, admin-created Cognito identities with mandatory
TOTP MFA, encrypted on-demand DynamoDB conversation storage, and encrypted job
and failure queues. Outputs identify every data resource and the candidate
HTTPS origin. T29 adds bounded API and quarantined worker roles, permissions
boundaries and a seven-day API log group; see [role separation](runtime-permissions.md).
There are no subscriptions, domains, NAT gateways, model permissions, API
functions or worker consumers.

T31 adds a separate infrastructure-review role with scoped API log retention
permission and a local exact-plan controller. See [review and dispatch boundaries](infrastructure-review.md).
This does not enable stack deployment; the template's named roles now require
a stack name of at most 51 characters.

Every resource and output has an account/region condition. Outside account
`145305170734` and `ap-southeast-2`, CloudFormation creates no resources; this is
a defense in depth condition, not an identity verification command. A deployment
controller must reject mismatched STS identity before making any mutation.
The existing Greenfield account must never be used.

Generate and run the offline boundary checks from the repository root:

```powershell
.\.venv\Scripts\python.exe deployment/hosting.py
.\.venv\Scripts\python.exe -m unittest tests.test_hosting -v
```

For schema lint, run `cfn-lint deployment/hosting.foundation.json --regions
ap-southeast-2`. With the approved Guard installation, run
`.\.venv\Scripts\python.exe deployment/validate_hosting.py`. The latter checks
`deployment/hosting.guard` and confirms rejection of an unsafe-bucket fixture.
These are project-specific rules, not a full AWS managed compliance assessment.

## Why the API and worker are not yet deployable

The existing browser runs SQLite transactions, process-local owner sessions and
throttles, and a `ThreadPoolExecutor` that continues after an HTTP response.
Lambda may freeze that environment at response completion. Its temporary disk
is not a durable multi-instance conversation database. A request adapter alone
would break accepted-job progress, recovery and authentication guarantees.
See the [AWS execution lifecycle](https://docs.aws.amazon.com/lambda/latest/dg/lambda-runtime-environment.html)
and [existing API constraints](deployable-api.md).

The current worker requires a local Docker daemon and durable host controller.
An ECS task definition alone does not implement its pinned-image verification,
artifact transfer, cancellation, isolated execution and receipt provenance.
No cloud worker equivalent has been verified.

Remaining implementation required for T28:

- Implement the state-store transaction contract on durable cloud storage,
  including immutable retries, leases, approvals, cancellation and evidence.
- Replace local sessions and throttles with hosted authentication. Require an
  exact configured Cognito owner subject; membership in a pool alone is not
  single-owner authorization. Add a reviewed login client and recovery flow.
- Dispatch accepted jobs durably with conditional claims and no replay of
  uncertain writes. Queue delivery is at least once. A failure queue is evidence,
  not authorization to retry a publication.
- Integrate an on-demand Lambda HTTP API and same-origin frontend routing,
  preserving HTTPS, Origin/Host, body limits and CSRF checks. Authenticated
  responses must never be cached. Replace the foundation's deny-all CSP only
  when the actual frontend's resource requirements are reviewed.
- Implement and verify the separate cloud worker transport, restricted task
  permissions, no credential exposure, no network during generated-code checks,
  bounded artifacts, cancellation and confirmed cleanup.
- Add deploy/package and exact-resource teardown tooling, then run hosted
  desktop/phone acceptance and recovery tests.

## Funding and deployment gates

Public [Free Tier service information](https://aws.amazon.com/free/) lists
candidate services; it does not establish this account's individual grant
coverage, feature eligibility or remaining balance. The historical T04 estimate
is not a quote for this template. Before deployment, verify STS account/region,
FREE/ACTIVE plan, current credit grants and expiration, per-service eligibility,
and regional prices for S3 storage/requests/version retention, CloudFront
requests/transfer, Cognito identity features, DynamoDB storage/read/write,
SQS requests, Lambda, API Gateway, logs, and any worker networking/image storage.
Record workload quantities and gross cost without assuming free allowances.

Deployment remains unauthorized by the task list. No deployment command is
provided while the runtime and cost gates are incomplete. Do not upgrade the
account. Keep the shutdown/teardown deadline of 13 April 2027 or any earlier
actual funding expiry. This foundation does not implement automatic shutdown.

## Teardown contract

Stateful resources use Retain for both stack deletion and replacement. Deleting
the stack alone deliberately **does not** remove all billable data resources.
Before an authorized teardown, stop producers/consumers, cancel active work,
confirm worker termination and export conversations/evidence. Record exact
physical resource IDs from stack outputs before deleting anything.

Keep the distribution disabled; wait for its deployed disabled state before
deletion. Remove all versions and delete markers from the exact owned frontend
bucket before deleting it. Delete retained queues only after preserving failure
evidence. Export and delete the exact conversation table. Set the retained
Cognito pool's deletion protection to INACTIVE, then delete that exact pool
after owner recovery/export decisions. Remove any subsequently added artifacts,
logs, images and worker resources separately. Verify absence with resource reads
and billing follow-up; do not treat stack DELETE_COMPLETE as full cleanup.
No teardown has been executed or proven here.

T29's API log group is also retained: export permitted audit evidence and remove
that exact log group separately when teardown is authorized. The stack owns the
service roles and boundaries; stop their consumers and revoke active sessions
before deletion. Do not delete the human setup role/profile as part of this stack.

## Verification limits

All four offline tests passed on 29 October 2026, checking deterministic output,
account/region gating, disabled exposure, absent execution permissions and
retained private storage. Regional `cfn-lint` validation passed with exit code 0
and no findings. Guard 3.1.2 passed all six project rules with zero violations;
the unsafe-bucket negative control was correctly rejected. Account-aware
validation, deployment, cost verification and complete resource teardown remain
unverified. The Guard CLI was installed with owner approval; no application
dependencies were changed.
