# Disposable isolated cloud worker

The `personal-dev-agent-worker` stack creates a dedicated VPC/subnet, no-ingress
firewall, private encrypted versioned artifact bucket, bounded instance role and
launch template. Creating the stack launches no EC2 instances. Hosts are created
only by the explicit owner controller with a pinned numeric template version and
one instance per durable dispatch claim.

The trusted host downloads an immutable, SHA-256-verified runtime package and a
hash-bound job manifest. It builds the existing digest-pinned worker image and
uses `DockerWorker`, preserving its non-root user, read-only root, private tmpfs,
no host mounts, no network, dropped capabilities and resource/output caps.
Generated code receives no AWS credentials or Docker socket. The host profile
can read only the reviewed code version and job inputs and write bounded receipts;
it has no model, repository-publication or setup permissions.

The host has an OS watchdog at fifteen minutes and instance-initiated shutdown
terminates it. Its encrypted root volume deletes on termination. The controller
records a claim before RunInstances, uses an idempotency token and never retries
an uncertain launch. Reconciliation is read-only and binds the job, payload,
stack and AWS's immutable launch-template tags. Cancellation verifies ownership
before terminating the exact instance. Completion requires container cleanup and
confirmed EC2, volume and network-interface removal.

## Live evidence

- `evidence/t28-cloud-worker.json`: non-root execution, absent AWS environment
  credentials/host files and denied metadata access passed on real EC2/Docker;
  exit 0 and container/instance/disk/interface cleanup confirmed.
- `evidence/t28-cloud-worker-cancellation.json`: cancellation of a running host
  passed with confirmed cleanup. Preventing all generated-code execution is not
  claimed because cancellation can race completion.
- `evidence/t28-cloud-worker-artifacts.json`: a real remote unittest passed,
  returned `artifact.txt` containing `artifact-ok`, reported Python 3.14.7 and
  completed artifact collection and cleanup.
- `evidence/t28-cloud-worker-attempt1.json`: the first host was cleaned up after
  a transient S3 read connection failure; no execution success is claimed.

The worker template passed schema lint and four Guard rules. Nine lifecycle and
journal boundary tests passed. AWS pricing reported Sydney Linux t3.small at
USD 0.0264/hour; fifteen minutes of compute is USD 0.0066, before IPv4, disk,
requests and transfer. Each rehearsal checked an ACTIVE Free plan with at least
USD 1 credit remaining. These estimates are not an AWS spending cap or billing
reconciliation.

## Explicit owner interface

`python -m deployment.verify_cloud_worker` runs the bounded isolation rehearsal.
`--input manifest.json --evidence receipt.json` runs a reviewed manifest containing
exactly `files`, `operation` (`python` or `unittest`) and `entrypoint`. Source/path,
size and secret-path restrictions are validated before dispatch and on the host.
The controller uses temporary setup credentials privately in memory; they are
never staged, logged or transmitted to the host. The host uses its separate role.
This interface is not enabled as an automatic chat tool.

Launch-template version 2 is deployed with fixed calendar-expiry checks and
worker step duration/limit reporting. The isolation/artifact receipts above bind
version 1; the T32 emergency worker receipt binds version 2 and confirms guard
termination and cleanup. Scheduled controls are tracked in operational-controls.md.
The owner controller now finalizes a terminal journal state only after confirmed
resource cleanup; the receipt digest makes completion immutable and dispatch
remains non-replayable. Full retained-resource teardown remains a T28 gate.
