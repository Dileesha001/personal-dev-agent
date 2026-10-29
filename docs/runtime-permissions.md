# Setup, runtime and worker separation (T29)

The local hosting template now defines separate service identities with explicit
capability ceilings. No roles were provisioned and no running cloud service was
changed. T28's cloud adapters and worker transport remain incomplete; these are
reviewed infrastructure definitions and tested local isolation controls, not
proof of a deployed security boundary.

## Identity and permission matrix

| Identity | Trusted caller | Allowed scope | Excluded capabilities |
| --- | --- | --- | --- |
| Human setup | Owner's `personal-dev-agent-setup` browser login | Existing `AccountFullAccessRole`, only for individually authorized setup | Never loaded by API, model or generated code |
| `RuntimeRole` | Lambda service | Get/put/update/delete/query on this stack's conversation table, send references to this stack's job queue, write streams/events in this stack's API log group | IAM, PassRole, STS role assumption, Secrets Manager, SSM, KMS, Bedrock, S3, worker launch and infrastructure writes |
| `WorkerRole` | ECS tasks from the agent account and Sydney | Explicit deny of all AWS API actions in identity policy and boundary | No state, secrets, model, GitHub or setup access |

There is no deployed API or ECS task using these roles yet. Future generated-code
tasks must omit `taskRoleArn` completely, keeping even denied credentials out of
the task. The deny-all role is a quarantined identity for policy review, not a
reason to inject credentials. AWS STS GetCallerIdentity can report identity even
when explicitly denied; absence of useful AWS permissions is not the same as
absence of credentials.

The runtime identity policy and permissions boundary contain the same exact
grants, explicit denials for those actions on other resources, and a deny for
every other capability. A later broad identity or resource grant cannot silently
widen these capabilities. Boundaries do not grant access themselves. Trust only
allows service assumption; neither the setup user nor the runtime role can
assume the worker role through its trust document.

Lambda trust uses the documented `lambda.amazonaws.com` execution-role principal.
Do not add unsupported SourceArn conditions to Lambda execution-role assumption.
The deployment identity must control which function receives this role. ECS trust
uses SourceAccount plus an account/region ECS SourceArn pattern: AWS does not
support narrowing that task-role condition to a particular cluster. These are
service trust controls, not application owner authentication.

## Setup and future task execution

Keep setup credentials outside the repository and never run the API from the
setup login shell with live services enabled. The existing owner-operated
evaluation has its own temporary, model-scoped role and admission ledger; it is
not this hosting API. The hosted role deliberately has no inference permission
until model integration and current funding checks are reviewed.

Future Lambda configuration must reference `RuntimeRole.Arn`, never a parameter
accepting an arbitrary administrative role. A human deployment policy may grant
`iam:PassRole` only on that exact output ARN with `iam:PassedToService` equal to
`lambda.amazonaws.com`. ECS task launch must use a separate reviewed agent
execution role for image pulls/log delivery. That role is not a task role and
must never be mounted, passed as environment variables or used as a generated-code
identity. No task execution role is created here because the image repository and
cloud transport are not implemented. Do not substitute the setup role to make
missing permissions work. Deployment policies and additional grants need a new
review when T28's concrete functions, images and task definitions exist.

## Secret paths and enforcement

- Human AWS sessions stay in the named CLI profile outside the workspace. No
  long-lived access keys are created. Settings never retain those credentials.
- The local GitHub App RSA key stays in the Windows current-user DPAPI vault,
  outside workspace reads and worker mounts. Human `gh` tokens are separate.
  Installation tokens stay in the trusted connector and are revoked after use.
- Local owner login secrets stay in the controller environment, never in
  frontend assets, job payloads or model requests. Hosted Cognito integration
  must replace process-local authentication before deployment.
- Trusted local Git and Docker child processes now receive an allowlist of OS
  paths/configuration, not inherited application secrets, AWS credentials,
  AWS profiles, bearer tokens, proxy credentials or arbitrary environment values.
  Git also disables global/system configuration and hooks through its existing
  controlled command wrapper. Host home/config paths remain available to trusted
  control binaries; this is not a sandbox against compromised host binaries.
- Worker image environment keys and values are validated against inert pinned
  Python metadata. Unknown keys, malformed/duplicate entries, nonstandard PATH,
  wrong Python version and baked credential values fail closed. Container inspect
  still verifies the exact resulting environment, no mounts/network, non-root,
  resource caps and immutable image ID. Image provenance matters: environment
  checks cannot find secrets hidden in arbitrary filesystem layers.
- Workspace secret-name exclusions, bounded text reads and content redaction
  remain active. Redaction is best effort, not proof that arbitrary source or
  model output cannot contain secrets. Only selected repository text/patches may
  cross the worker/model boundary; never send credential dictionaries or full
  process environments.

The template contains only public resource identifiers and policies; there are
no secret values, secret parameters or Secrets Manager reads. When a hosted
connector requires a secret, first define its broker and exact ARN permission,
retrieve it only in the trusted controller, and keep it out of Lambda plaintext
configuration, frontend bundles, queues, task definitions and generated code.
No cloud secret retrieval is enabled by T29.

## Rotation, revocation and recovery

1. **AWS setup session:** end the CLI login session using the supported CLI
   logout for the named profile; revoke the upstream login/session if compromised.
   Deleting a local cache alone does not revoke already issued credentials.
   Reauthenticate the owner and verify account `145305170734` before recovery.
2. **Runtime role:** stop API admission and active work first. For a compromise,
   apply an explicit deny and use IAM's revoke-active-sessions procedure on the
   exact owned role. Trust-policy removal alone blocks new assumption but does
   not invalidate issued sessions. Stop/replace affected compute, review logs,
   rotate any exposed downstream secret, and verify a fresh scoped identity.
3. **Worker:** cancel jobs, stop exact owned containers/tasks and confirm cleanup.
   Reject and replace compromised image digests; do not reuse an uncertain
   container. No generated-code AWS keys should exist to rotate. If credentials
   were accidentally exposed, treat their issuing identity as compromised too.
4. **GitHub App key:** stop connector operations; for compromise suspend the
   installation and remove the compromised key in App settings promptly. Revoke
   outstanding installation tokens (removing a signing key alone is insufficient).
   Generate a new key directly into the approved vault via the existing setup
   workflow, then reverify exact App/installation/repository scope. For routine
   rotation validate the replacement before retiring the old key. Never copy the
   DPAPI vault into a worker or cloud image.
5. **Owner login:** for the local preview stop the server, replace the secret
   privately and restart; sessions are process-local and become invalid. For
   hosted Cognito, disable the exact owner and globally sign out/revoke tokens;
   enforce owner-status/session revocation in the future API because a previously
   issued JWT can still pass offline signature/expiry validation. Reset MFA only
   through an owner-verified recovery procedure.
6. **Future Secrets Manager values:** stop consumers, create and validate a new
   version privately, switch the approved version, revoke the old upstream
   credential, clear in-process caches/restart consumers, then verify. Rotating
   only a stored version does not revoke the upstream credential. Delete obsolete
   values only after recovery and retention decisions.

These procedures are an operating contract; no live credential rotation or
revocation was executed for T29. Keep evidence to role/resource identifiers,
timestamps and safe outcomes. Never include secret values or raw SDK errors.

## Verification and limits

Offline tests exercise exact runtime capability scope, explicit denials,
worker quarantine, trust restrictions, host environment filtering and rejection
of credential-bearing images. CloudFormation lint and Guard validate the
template separately. Real local Docker checks verify normal execution and
credential denial with filtered host processes. No IAM simulator, Access
Analyzer, cloud role assumption, hosted task execution or cloud revocation drill
is claimed. Those remain deployment/release checks under T28/T35/T36.

On 29 October 2026 the targeted development/isolation run passed 40 tests; the
final focused run passed 21 overlapping tests, including two added credential
regressions. All three real Docker checks passed with cleanup confirmed.
Schema lint reported no findings, and seven Guard rules plus unsafe-bucket and
missing-worker-boundary negative controls passed. The broader journal suite's
Windows symlink privilege check could not run successfully in this shell; no
full-baseline pass is claimed. Details are in the
[verification record](evidence/t29-runtime-permissions.json).

References: [Lambda execution roles](https://docs.aws.amazon.com/lambda/latest/dg/lambda-intro-execution-role.html),
[ECS task roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html),
[ECS execution roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_execution_IAM_role.html),
[permissions boundaries](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_boundaries.html),
[GetCallerIdentity semantics](https://docs.aws.amazon.com/STS/latest/APIReference/API_GetCallerIdentity.html),
[revoking role sessions](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html).
