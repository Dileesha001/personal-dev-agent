# Deployment and exact resource removal

The application, worker, artifact, alert and operational templates in
`deployment/` target only account `145305170734` in `ap-southeast-2`. The installed
parameter files pin immutable S3 package versions. They contain resource
identifiers, never login credentials. `aws login --profile personal-dev-agent-setup
--region ap-southeast-2` supplies temporary setup credentials; runtime and worker
roles are separate. Do not upgrade the account or deploy into Greenfield.

Deployment order is artifacts, alerts, application, worker, then operations.
Generate application/worker/operations JSON with their Python modules. Package
with `python -m deployment.package_runtime`, upload to the private artifact
bucket using the returned SHA-256 as the key, and record the exact S3 version.
Validate templates and Guard rules, then use CloudFormation with the reviewed
parameters and `CAPABILITY_IAM`. Copy outputs into dependent parameter files.
CloudFormation outputs supply URLs, pool/client IDs, state/queue identifiers,
launch-template versions and data buckets. Preserve the existing OwnerSubject
on updates. New application deployments default to denying access until the
owner has enrolled; never put a password or authenticator secret in parameters.

`deployment.create_teardown_rehearsal` reproduces the application and worker
foundations with the same templates and immutable code, under separate tagged
stack names. It enrolls no owner, writes no conversation and launches no worker.
The shared production artifact bucket is an input, not a rehearsal-owned
resource. Its deletion is therefore excluded from the rehearsal plan.

`deployment.package_application` packages the reviewed assets from
`personal_dev_agent/web/` and generates public auth configuration from stack
outputs. Upload that output directory to the exact application bucket and invalidate
the exact CloudFront distribution on changes. Configure the public Cognito
pool/client/domain values from outputs as described in `hosted-login.md`.
Initialize shared admission only after fresh funding checks and owner enrollment;
deploy the operations stack before using hosted jobs. Activation and restore
commands are in `deployment.manage_admission`; restore requires a captured
configuration and exact disabled generation.

## Removal workflow

`deployment.teardown` first snapshots an exact owned stack ID, template digest
and physical resource IDs. It refuses active tagged workers and any retained
bucket versions/delete markers, table items, queue messages, users or log events.
This protects existing owner data. Backup/export and explicit data disposition
are separate recovery work; this tool never silently purges nonempty resources.

```powershell
.\.venv\Scripts\python.exe -m deployment.teardown personal-dev-agent-teardown-worker --plan .setup-temp/worker-plan.json
# Review the generated resource list and returned digest, then pass both exact values:
.\.venv\Scripts\python.exe -m deployment.teardown STACK_ARN --plan .setup-temp/worker-plan.json --apply-sha256 PLAN_SHA256
```

Apply rejects any resource/template drift before stopping producers. It disables
owned scheduled rules and Lambda admission, disables CloudFront and waits for
deployment, then rechecks retained data. CloudFormation removes stack-managed
resources; the tool separately deletes exact retained empty buckets, tables,
queues, Cognito pools and log groups. Cognito deletion protection is removed
only for the exact empty pool. Absence checks follow asynchronous deletion;
access denied is never treated as absence. Receipts distinguish deletion requests
from verified removal. A failure leaves service stopped and requires inspection;
do not blindly rerun an uncertain destructive operation.

For a complete deployment, stop operations first, then application and worker
producers, and remove the application, worker, operations, alerts and artifacts
stacks in dependency order after owner data decisions. Preserve the human setup
role and profile. The production conversation/identity resources remain intact
during rehearsal. Retained storage continues to incur any applicable charges
after execution shutdown until explicitly removed.

The two rehearsal stacks reached CREATE_COMPLETE, then DELETE_COMPLETE. Their
43 explicit stack resources were removed, including nine retained resources
whose absence was independently checked. Plans and receipts are
`evidence/t28-teardown-{app,worker}-{plan,receipt}.json`. A transient connection
closed during the application's final observer; `--verify-only` resumed only
read-only absence checks, with no deletion replay. SDK reads now use bounded
retries while mutations remain single-attempt. `evidence/t28-final-hosted-health.json`
confirms the separate production service is healthy. Six teardown boundary tests
passed. T36 subsequently verified encrypted owner conversation backup/restore, real
rollback and removal of a data-bearing disposable recovery stack; see
[recovery scope and procedures](recovery-and-teardown.md). Production owner
data and hosting remain intact. T35 release-workflow evidence remains separate.
