# T40 scoped hosted connector credentials

The owner approved the quoted **USD 12.89 monthly project allowance** and
requested continuation. [The approval record](evidence/t39-owner-approval.json)
adopts that amount, not the earlier USD 15 candidate. It does not establish
actual billed costs or individual grant eligibility, create an AWS hard cap,
authorize a paid-plan upgrade or enable automatic hosted live execution.

T40 adds a credential-only stack, `personal-dev-agent-connectors`, in account
`145305170734`, Sydney. It contains one retained Secrets Manager signing secret,
four dedicated stage roles/boundaries and an explicit secret resource-policy
denial. It creates no permanent Lambda functions, workers, model jobs or public
endpoints. The five existing application/operations stacks remain separate.

## Credential ownership

| Identity | Available capability | Credential boundary |
| --- | --- | --- |
| GitHub read broker | Exact signing secret, scoped installation-token issuance | Trusted broker handles the App key; downstream readers receive a read token only |
| GitHub publication broker | Same pinned App credential; write-profile token issuance | Broker additionally requires a trusted publication-authorization callback; absent authorization fails before key access |
| Hosted model stage | Invoke only the selected Sydney Qwen3 Coder model | Lambda-provided temporary role credentials; no signing-secret access |
| Hosted AWS-read stage | Exact five business-stack inventory and funding reads | Temporary role credentials; explicit signing-secret denial; no infrastructure mutation |
| Existing browser API/generated-code worker | No new credential grant | No signing-key permission or new role-assumption/PassRole capability added |

Runtime stages obtain temporary credentials from their execution roles, not
the owner's setup profile or exported access keys. No signing material is placed
in a public asset, job, model input, worker container or repository. Runtime
model/worker/publication integration and exact stage-function invocation grants
remain T41–T46 work. The secret uses managed encryption; no new customer-managed
KMS key was provisioned.

The IAM baseline was generated with IAM Policy Autopilot **0.4.0**, without
uploading its output. The reviewed template narrows its wildcard secret/KMS
baseline to the exact secret and permitted encryption contexts. Default Lambda
environment decryption is allowed only through the Lambda service for the
specific future stage function and disposable probe. Decryption of other
contexts/services is explicitly denied. Model and AWS-read roles still
explicitly deny Secrets Manager access.

## Pinned provider and broker

`personal_dev_agent.github.hosted` provides `SecretBinding`, `runtime_secret`,
`PinnedAppSecret` and `HostedTokenBroker`. These are trusted controller APIs,
not browser routes or model tools. Constructing/importing the module creates no
AWS clients or live activation.

A binding fixes the complete agent-account secret ARN, immutable version ID,
expected App client ID and broker purpose. The factory freezes one temporary
credential identity, pins STS/Secrets Manager endpoints, disables ambient
endpoint overrides/proxies, bounds SDK response bodies/timeouts and uses one
SDK attempt. Key retrieval requires current admission and the exact expected
broker role before the secret read, with additional admission checks around it.
Wrong owner account, setup/model/worker role or opposite broker role fails closed.

The response must match the requested ARN/version and contain only the pinned
App ID/client ID and a valid RSA key. Oversized, malformed, duplicate-field,
foreign or changed responses return fixed safe errors. There is no fallback
to an unpinned `AWSCURRENT` value or an ambient human GitHub token. Version
pinning is enforced by the application; the broker IAM permission covers the
exact secret's versions rather than claiming version-specific IAM isolation.

Before issuing a downstream token, the broker verifies the actual App's
installation/write profile, sandbox-only selection and excluded source-repo
denial using the existing verifier. Its verification probes are revoked. The
returned token is narrowed to the requested fixed read/publication profile and
exact repository ID, checked for permissions, selection and bounded expiry,
and revoked when its context closes. Token values and App keys are hidden from
normal object representations and must never be serialized as job evidence.
Publication authorization is rechecked before issuance and before return.
This callback is not a new approval system: T44/T45 must connect the existing
exact persisted plan/decision/dispatch checks before publication is enabled.

The signing broker is a trusted security boundary. The installed App has write
permissions, so a compromised signing broker/key can exercise that installation's
scope. Downscoping protects downstream stages, not a compromised root signing
key. A separate read-only App would require an explicit new authentication/scope
decision. No repository selection or App permission was expanded in T40.

## Deployment and verification scope

`deployment/connectors.py` generates `connectors.json`; `connectors.guard`
contains four project rules. The secret starts with an intentionally invalid
generated placeholder; the owner bootstrap privately copies the existing
credential from the DPAPI vault directly into the exact encrypted secret version.
The private key is never written to a temporary file, template, CLI argument or
console. Nonsecret role/secret/version references appear in the receipt.

The final template passes **cfn-lint 1.59.0**, the four Guard rules and negative
controls rejecting missing role boundaries and a public-policy bypass. Those
local checks do not prove live IAM behavior; the deployed-role probes provide
separate evidence. Account audit preflight observed CloudFormation Event history
but no persistent Sydney CloudTrail trail. Audit retention is limited to that
90-day history; no trail was created or billing settings changed by this task.

The live verifier initially attempted short-lived owner-role assumptions.
AWS denied them, even though the source-role simulation allowed the operation.
All temporary trust changes were restored to Lambda-only. These failures are
not counted as successful credential tests. A real temporary Lambda was then
used with the intended execution roles. Its package contained reviewed source
and the existing pinned Linux crypto dependencies; no secret was packaged.
The first upload's closed connection was reconciled by an explicit absent
function read before a fresh attempt.

The service-role drill verified pinned key access, a sandbox read token and
remote HTTP 401 after revocation. It also attached an issued-before deny to
the read-broker role and verified that the existing Lambda role session could
no longer retrieve the signing secret. Removing role trust alone was not used
as proof of session revocation. The first model-role probe exposed an explicit
deny of Lambda environment decryption. An attempted service/context exception
also failed at runtime. The final template removes those extra KMS grants;
the disposable probe uses no custom environment variables. Its nonsecret
ARN/version/client binding is packaged with the trusted source. Future stage
functions must use reviewed code-bound configuration or separately validate
any environment-decryption permissions before deployment.

The live receipt records results and exact temporary-function cleanup. No live
model invocation, repository mutation or generated-code worker was needed.
The four roles and retained signing secret remain for subsequent integration;
hosted browser chat remains mock-only. Secret storage is estimated at USD 0.40
per month plus requests, within the approved project allowance. Actual billing
was not reconciled during T40. The subsequent [T39 closure](funding-decision.md)
supports a bounded Free-plan pilot using available charges/credit offsets and
the active Free-plan contract; it does not enable this integration automatically.

## Rotation, revocation and recovery

1. Disable affected stage admission/invocation and stop active credential-bearing
   work. Preserve safe intent/audit records; do not log secret bodies or tokens.
2. For routine key rotation, obtain and validate the replacement App key through
   the owner-controlled workflow, put it privately into a new immutable secret
   version, and update the trusted version/client binding only after scope
   verification. Revalidate the DPAPI/local setup separately; a cloud version
   change does not rotate the local vault automatically.
3. For compromise, remove/suspend the affected GitHub key/installation promptly,
   revoke known installation tokens and stop affected compute. Removing an App
   key alone does not revoke already issued installation tokens. Their expiry
   or installation suspension must cover unknown outstanding tokens.
4. Revoke already issued broker-role sessions with an exact role-scoped,
   issued-before deny; block new access as needed. Trust removal only stops new
   assumptions. The drill's `T40RevokeProbeSessions` deny fence remains attached
   with its recorded cutoff. It grants nothing and does not affect sessions
   issued after that cutoff. Account for this audited extra inline policy when
   reviewing stack state; do not remove it while older credentials may be valid.
5. Restart affected trusted processes with fresh temporary credentials and the
   newly verified binding. Recheck fresh funding/admission and preserve all
   usage reservations/uncertain writes. Never resume an old publication approval
   merely because credentials work again.

Old Secrets Manager versions are not revoked GitHub keys. Removing staging
labels or changing `AWSCURRENT` is not a substitute for upstream revocation or
stopping cached/in-flight work. Python cannot guarantee cryptographic erasure of
every in-memory copy; the isolation boundary is the trusted process and role.

The secret has Retain policies. Existing generic teardown deliberately does not
silently purge retained signing secrets. Before retiring the connector stack,
decide whether the cloud copy or App key is still needed, stop broker use and
revoke affected sessions/tokens. Remove only exact owned resources, then apply
an explicitly reviewed secret retention or recovery-window deletion decision.
No forced secret deletion or App removal is part of T40. Off-device key/identity
recovery remains T50; conversation backups do not contain this signing key.

[Completion evidence](evidence/t40-completion.json) binds the implementation
hashes and four strict offline-suite receipts (482 tests, no failures or skips).

See [operating guide](operating-guide.md), [funding decision](funding-decision.md),
[integrated design](integrated-hosted-workflow.md) and
[remaining release tasks](remaining-release-tasks.md).

## Repeating the owner verification

Run from the repository root with the account-pinned setup session and an
explicitly reviewed template digest. `python -m deployment.verify_connector_credentials
--apply-template-sha256 <digest>` creates the credential stack and privately
copies the existing validated DPAPI App key. `--resume` reuses the exact recorded
stack/version and accepts a completed stack update. It does not modify role trust
or run role assumptions. Do not rerun bootstrap over a completed live receipt
without preserving the earlier evidence.

Stage the existing lockfile-pinned cryptography/cffi/pycparser Linux x86_64 wheels
under `.setup-temp/t40-lambda-deps`; this is probe packaging, not an application
dependency upgrade. Then run:

```powershell
.\.venv\Scripts\python.exe -m deployment.verify_connector_lambda --apply-template-sha256 <digest>
```

The command verifies local generator/digest, deployed template, fresh funding and
recorded private binding before creating only the fixed disposable probe. It
records create intent/package digest before the request, checks cleanup ownership
and deletes that exact function in `finally`. If creation has an uncertain
transport outcome, inspect the exact function/package/tag state before retrying;
do not overwrite or delete an unknown function. The issued-before role deny
remains as recorded. The probe packages identifiers only, never the signing key.
