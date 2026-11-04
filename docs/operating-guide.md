# Owner operating guide

Verified baseline: **3 November 2026, T01–T37 complete for their documented
scopes**. This guide covers routine operations; linked task guides retain exact
implementation details and dated evidence. Automatic hosted live execution and
physical-phone acceptance remain broader release limitations.

## Choose the interface

| Purpose | Supported interface | Boundary |
| --- | --- | --- |
| Chat, history, cancellation, reconnect | Local preview or [hosted workspace](https://d342p3wbtny2ux.cloudfront.net/) | Offline mock replies |
| Browser action review | Authenticated saved plans | Approve/reject/revoke and single-use simulation only |
| Local edits and tests | Trusted durable development controller | Explicit file scope, pinned commit/image, isolated Docker |
| Cloud checks | `deployment.verify_cloud_worker` | Reviewed manifest; disposable EC2/Docker |
| Real repository publication | `personal_dev_agent.github.publish_live` | Exact owner-approved worker result; sandbox draft PR |
| Live model work | Explicit funded browser text panel or trusted owner controller | Shared quotas; admission disabled after T41 verification |
| AWS reads or retention plans | Dedicated T30/T31 controllers | Selected account/role/stack; narrow approved operation |

Browser approval cannot authorize real worker, GitHub or AWS execution. T35's
model-generated fix reached approved draft PR #4 through the separate owner
interfaces. See [acceptance results](acceptance-jobs.md).

## Install and configure

The verified environment is Windows PowerShell, Python **3.14.7**, uv **0.13.4**
and, for execution, Docker Desktop's Linux/WSL2 engine. Run from the repository
root. The basic mock needs only the standard library; all extras install the
locked web, GitHub signing and Bedrock SDK dependencies:

```powershell
uv sync --locked --python 3.14.7
# For optional connectors, HTTPS runtime and integration checks:
uv sync --locked --all-extras --python 3.14.7
.\.venv\Scripts\python.exe -m personal_dev_agent --help
```

Without uv, `python -m venv .venv` supports the dependency-free mock using the
verified Python version; it does not install optional dependencies. Use the
committed lock for reproducible optional installs.

Configuration comes from the terminal environment; `.env` is **not** loaded
automatically. Defaults use the startup directory as workspace and
`data/agent.sqlite3` for history. An explicit local setup is:

```powershell
$env:MODEL_PROVIDER = 'mock'
$env:MODEL_NAME = 'offline-mock'
$env:AGENT_WORKSPACE = 'E:/personal-dev-agent'
$env:AGENT_REPOSITORIES = 'Dileesha001/personal-dev-agent-sandbox'
```

Use the appropriate absolute workspace on another PC. The allowlist records
scope; it grants no access by itself. Unknown `AGENT_` names, invalid limits
and live/mutation/worker enable flags fail validation. Restart after changing
configuration. [Configuration](configuration.md) lists all supported settings.

## Local chat and owner login

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --message 'Hello' --request-id hello-001
.\.venv\Scripts\python.exe -m personal_dev_agent --history
.\.venv\Scripts\python.exe -m personal_dev_agent --history --conversation CONVERSATION_ID
.\.venv\Scripts\python.exe -m personal_dev_agent --report JOB_ID
.\.venv\Scripts\python.exe -m personal_dev_agent --read-workspace README.md
```

Reuse a request ID only for the same input/conversation. After a lost response,
inspect saved work before submitting again. A repeated request does not
authorize replay; different input under the same ID is rejected. Default
retention removes inactive conversations after 30 days. Worker/publication and
usage journals have separate retention boundaries. Back up needed history
before `--delete-conversation ID`; deletion preserves request tombstones.

Generate a random local owner secret of at least 32 characters:

```powershell
$env:AGENT_OWNER_SECRET = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
.\.venv\Scripts\python.exe -m personal_dev_agent --web
```

Save the value privately in a password manager and enter it at
`http://127.0.0.1:8765`. Never put it in a URL, Git or a job. The preview binds
only to loopback; do not expose it through a public port/proxy. Sessions expire
after 30 minutes; logout or restart invalidates them. Stop the preview, replace
the secret and restart to rotate access. See [local authentication](owner-authentication.md)
and [saved browser jobs](browser-jobs.md).

Hosted access uses the existing Cognito owner identity with MFA, not the local
secret. There is no public registration. Sign in at the hosted URL; after
expiry sign in again and reconnect to saved work. [Hosted login](hosted-login.md)
documents provisioning. Keep MFA recovery information outside Git. Physical
phone/Safari acceptance remains unverified; Chrome mobile viewports were emulated.

## Permissions and real development

The only agent AWS account is **145305170734**, workload region
**ap-southeast-2**. Funding control-plane reads use the documented `us-east-1`
exception. Greenfield is excluded. Human setup uses temporary
`personal-dev-agent-setup` credentials; runtime, worker, read and review roles
remain separate. Verify identity before owner account operations:

```powershell
aws sts get-caller-identity --profile personal-dev-agent-setup --region ap-southeast-2 --no-cli-pager
```

For expired sessions, renew the named browser-login profile using
[credential handling](credentials.md), then verify identity again. Do not copy
caches, create long-lived keys or give the model the setup profile. Restricted
Windows processes may lack access to the owner's profile, DPAPI or Docker pipe
even when the owner's terminal works.

The GitHub App is pinned to the sandbox repository, installation and permission
profile. Its private key stays in the current-user DPAPI vault outside the
workspace. Read commands reject the expanded write profile; publication
preparation after the approved upgrade uses `--write-profile`. The App cannot
publish to this source repository. Human commits/pushes of this project are a
separate owner-authorized path.

Follow [worker setup](isolated-worker.md) to build the worker-only context and
select an immutable image ID. A fixed smoke test is:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.worker --image REVIEWED_SHA256_IMAGE_ID
```

For actual edits, use [controlled development](controlled-development.md) and
[durable recovery](development-recovery.md): pin the base commit, file scope,
patch digests and tests. Require baseline/final success, a failing defect
regression where applicable, reviewed diff and confirmed cleanup. Generated
code receives no network, host mounts, credentials or Docker socket.

Real publication uses the same workspace/state as the completed durable job.
Follow [publication](github-publication-live.md): prepare with the correct
profile, review the full diff/checks/target, approve the displayed digest, then
execute within 15 minutes. Changed plans need fresh review. Existing-branch
updates, force pushes, merges and deletions are unavailable. Interrupted writes
are reconciled by reads; lost responses never authorize another POST.

[AWS reads](aws-reads.md) and [infrastructure review](infrastructure-review.md)
retain their explicit T30/T31 live-role/acceptance limits. They are not general
AWS administration or deployment tools. [Authorization](authorization-matrix.md)
and [role separation](runtime-permissions.md) define scope and revocation.

## Deploy or update hosting

The five production stacks are `personal-dev-agent-artifacts`,
`personal-dev-agent-alerts`, `personal-dev-agent-login`,
`personal-dev-agent-worker` and `personal-dev-agent-operations`. The application
stack is named `login`; `hosting.foundation.json` is a historical local foundation.

Before deployment, verify account, fresh funding/coverage and reviewed changes.
Preserve `OwnerSubject`, conversation state and identities. Do not upgrade the
billing plan or enable subscriptions. [Deployment and teardown](deployment-and-teardown.md)
provides the sequence: artifacts, alerts, application, worker, operations.
Dependent parameters come from exact stack outputs. Runtime packages use
immutable S3 versions and SHA-256 keys. Public frontend packaging contains only
reviewed assets and public Cognito configuration. Validate templates/Guard
rules, deploy the reviewed change, upload frontend assets and invalidate only
the exact distribution when required.

Capture prior template, parameters and immutable package version before an
update. On failure inspect CloudFormation events; rollback uses the reviewed
prior configuration while preserving owner/data resources. T36 proved rollback
and removal in a disposable stack, not automatic rollback of arbitrary
production changes or GitHub effects. Hosting updates do not activate live chat.

Read-only hosted status/health commands are:

```powershell
.\.venv\Scripts\python.exe -m deployment.manage_admission status
.\.venv\Scripts\python.exe -m deployment.verify_hosted_health --report .setup-temp/hosted-health.json
```

Cloud-worker/job, scheduled-disable and live-evaluation scripts can create
resources, jobs, inference usage or operational effects. They are explicit
drills, not generic health probes.

## Provider switching and costs

The [T39 funding decision](funding-decision.md) reconciles the available account
charges and credits and supports a bounded Free-plan pilot within the approved
USD 12.89/month project allowance. This is not a hard billing cap or permission
to upgrade the plan. New live stages must pass fresh funding, feature eligibility,
usage and exact permission checks. T41 text-only chat is verified; broader
worker, repository and publication integration remains pending.

The ordinary composer supports only `mock` / `offline-mock`. The separate
[funded text panel](hosted-model-admission.md) supports the approved Bedrock model
through shared authority. Use the linked owner commands to inspect, explicitly
authorize or disable it; it is currently disabled. A Bedrock/OpenAI model name or
`AGENT_ENABLE_LIVE_MODEL=1` does not switch it. The separately tested live
adapter uses Bedrock Converse with `qwen.qwen3-coder-30b-a3b-v1:0` in Sydney.
The `ResponsesModel` placeholder remains disabled; there is no automatic fallback.

To change the live provider/model: disable shared admission; verify current
lifecycle, API/tool support, exact role scope, funding/service coverage and
pricing; implement/select a shared-contract adapter; explicitly update trusted
admission bindings; pass offline failure/usage checks; then run a separately
authorized bounded coding evaluation. Preserve ledger history and unresolved
reservations. Environment flags bypass none of these requirements. See
[adapter boundary](bedrock-adapter.md), [model selection](model-selection.md)
and [live usage](live-usage-and-evaluation.md).

Zero out-of-pocket cost remains a funding gate. T35 observed an active Free
plan and USD 199.98 aggregate credits on 3 November 2026. That is a dated
observation, not a current balance or service-coverage guarantee. Its evaluation
estimate was USD 0.003107 within a USD 0.02 allowance, including a retained
unknown-usage reservation. The 4 November T39 follow-up matches reported model
quantities to estimated provider charges and credits; the unknown-call reservation
stays intact and November is not final billed data.
Historical prices in task guides are dated estimates; recheck before use.

Live evaluation limits are 1,024 output tokens/call, 32,768 admission units/job,
100,000/day, one concurrent local job and USD 0.02 per authorization window/day.
Funding observations expire after 15 minutes. Unknown usage keeps its
reservation; overruns disable admission. All local controllers must share
`data/live-usage.sqlite3`:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.live health
.\.venv\Scripts\python.exe -m personal_dev_agent.live disable
```

Execution stops by **13 April 2027 20:43:30 UTC**, or earlier actual funding or
authorization expiry. The deployed expiry rule runs at that minute; application
checks enforce the fixed boundary too. Extending it requires a new verified
funding decision. Quotas/alerts are not an AWS billing cap: storage, requests,
logs, network, IPv4 and unrelated resources can still consume funds. T30 excludes
Cost Explorer calls. Do not assume execution shutdown removes storage charges.

## Shutdown, restore and retirement

Stop the local preview with Ctrl+C. Local ledger `disable` stops local controlled
admission; it does not disable hosted Lambda functions or remove cloud resources.
Before a planned hosted shutdown drill, capture the active configuration:

```powershell
.\.venv\Scripts\python.exe -m deployment.manage_admission capture --capture .setup-temp/before-disable.json
```

For an emergency, invoke the exact existing operations stack's `GuardFunction`
through the owner setup identity with JSON `{"operation":"disable"}`. Obtain
the function from that stack's outputs and verify account/stack identity. Do
not delay an emergency stop to obtain a missing capture. The guard disables
shared admission, sets both owned application functions' concurrency to zero,
terminates exact owned workers and sends the configured owner alert. Inspect
the response and cleanup evidence; an unconfirmed stop needs investigation.
Already executing Lambda invocations may finish. [Operational controls](operational-controls.md)
records the real emergency and scheduled-disable drills.

After verifying disabled admission/concurrency and worker cleanup, restoration
requires fresh eligible funding, the captured configuration, unchanged owned
resources and the exact observed disabled generation:

```powershell
.\.venv\Scripts\python.exe -m deployment.manage_admission restore --capture .setup-temp/before-disable.json --expected-generation DISABLED_GENERATION
```

Restore drains scheduled guard work and rechecks ownership/configuration; it
can take several minutes. Never guess a generation, use `initialize` to
overwrite existing state or bypass drift refusal. Recheck health and reconnect
to saved work afterward; do not replay uncertain jobs. Without a valid capture,
keep execution disabled until an owner-reviewed procedure establishes the
intended configuration.

Follow [T36 recovery](recovery-and-teardown.md) for encrypted `.dpapi` backups
and restore into a new local database or absent cloud owner record with its
producers stopped. Restore interrupts active jobs, marks in-flight tools
uncertain and revokes unused approvals. Credentials/MFA, sessions,
worker/publication journals and usage accounting remain separate. DPAPI needs
the original Windows user/machine protection context; off-device and regional
disaster recovery have not been established.

Full retirement requires verified backup and explicit disposition of retained
owner data, object versions, messages, identities and logs. Review the exact
stack/template/resource plan from `deployment.teardown` before applying its
digest. It refuses nonempty retained resources and never silently purges owner
data. Stop producers, follow documented dependency order and verify stack
deletion **and** retained-resource absence. Preserve the human setup role/profile
and keep Greenfield excluded. Production hosting was deliberately retained in T36.

## Troubleshooting and verification

| Symptom | Action |
| --- | --- |
| Configuration rejected | Check supported names/ranges, stale live flags and startup environment; `.env` is not loaded |
| Login denied or HTTP 401 | Check local secret versus hosted identity, expiry, exact URL/Origin and owner binding; sign in again |
| Lost response | Reconnect/read the existing job and request ID before submitting again |
| Interrupted job or uncertain external write | Preserve evidence; verify exact ownership and reconcile remote state; never infer failure or replay from timeout alone |
| GitHub scope/permission drift | Verify sandbox-only installation and expected read/write profile; use the credential rotation/revocation procedure |
| Model admission denied | Inspect health, funding age/expiry, disabled generation, quotas and unresolved reservations; do not delete the ledger |
| AWS profile/Docker pipe denied in sandbox | Use the authorized owner context and verify account/engine; do not copy credential caches into the workspace |
| Docker image/policy refused | Check Linux engine, reviewed digest and policy prerequisites; do not weaken isolation |
| Restore refused | Check DPAPI context, owner/schema/digest, new destination/sidecars and absent cloud record; preserve the original archive |
| Update/teardown failure | Inspect exact stack events, rollback state, ownership drift and nonempty retained data; uncertainty is not absence |
| Strict symlink/DPAPI checks fail | Use Windows administrator/current-user privileges; a skip is not a passing release check |

With locked extras installed, reproduce strict offline verification using:

```powershell
.\.venv\Scripts\python.exe deployment/verify_offline.py --ci
```

T36 passed **465 offline tests without skips**, 17 final targeted checks and
three real Docker recovery tests. T35 separately passed 23 Docker/HTTPS
integrations, five live-model cases, Chrome acceptance and approved draft PR #4.
These are dated results; a new CI run is a separate result. [CI instructions](continuous-integration.md)
cover credential isolation and optional integration prerequisites. Routine
offline checks require no owner service credentials and run no live inference.

The [checklist](task-list.md), [acceptance results](acceptance-jobs.md) and
[recovery evidence](recovery-and-teardown.md) retain exact scopes. Remaining
release work includes automatic hosted model/worker/publication integration,
physical-phone/Safari acceptance, billing reconciliation and a funded
post-credit hosting decision. PWA installation, arbitrary provider switching,
unrestricted shell/AWS tools and automatic merges are not implemented.

### Scoped hosted credentials (T40)

The [credential guide](hosted-credentials.md) documents the separate connector
stack, pinned secret/version, bounded model/AWS-read/broker roles, rotation,
revocation, compromise recovery and exact probe verification. This foundation
does not enable hosted live chat. Preserve the retained signing secret and the
recorded issued-before deny fence when reviewing recovery or teardown.
