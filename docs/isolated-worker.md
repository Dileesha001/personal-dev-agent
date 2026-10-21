# Isolated local execution worker

T12 adds `personal_dev_agent.worker.DockerWorker`. It runs explicitly supplied Python job files in a disposable Linux container, outside the API process. It does not reuse `OfflineRunner`, unpickle generated objects, mount the repository, or forward provider/connector credentials. Offline chat and the simulated tool loop remain unchanged. `AGENT_ENABLE_WORKER` remains disabled until job orchestration and policy integration are implemented.

T13's [controlled development interface](controlled-development.md) adds a version-2 image with fixed unittest execution and bounded workspace collection. Basic T12 Python runs still replace the bootstrap with the job process; version-2 check jobs use an idle PID 1, a separate checked exec process and an image-owned collector before cleanup. The build context now also includes `collect.py`. Networking, privilege and mount restrictions are unchanged.

## Local setup and use

Docker Desktop with the Linux/WSL2 engine is the verified Windows runtime. A local Linux Docker Engine with cgroup v2, seccomp and the required resource controllers is also supported by preflight checks but has not been separately verified on a native Linux host. Docker access is privileged host access: only trusted application code controls the Docker client, context, image and policy. Generated code cannot access the Docker socket.

Build from the small worker-only context, not the repository root:

```powershell
docker build --network=none -f deployment/worker/Dockerfile -t personal-dev-agent-worker:t12 deployment/worker
$workerImage = docker image inspect personal-dev-agent-worker:t12 --format '{{.Id}}'
.\.venv\Scripts\python.exe -m personal_dev_agent.worker --image $workerImage
```

The initial base-image download requires network access; execution does not. The Dockerfile pins official Python 3.14.7 slim to digest `sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d`. Its build context contains only the Dockerfile and trusted bootstrap/collector scripts. No packages are installed. Execution accepts a reviewed local immutable `sha256:` image ID and uses `--pull=never`; tags cannot select a different image at dispatch.

Trusted application code can submit explicit text files:

```python
from personal_dev_agent.worker import DockerWorker, WorkerLimits

worker = DockerWorker(reviewed_image_id, limits=WorkerLimits(timeout_seconds=10))
result = worker.run({"main.py": "print('hello from the disposable workspace')\n"})
assert result.cleanup_confirmed
```

Input is JSON over stdin: at most 100 files, 65,536 UTF-8 bytes per file and 1,048,576 serialized bytes in total. Paths must be safe relative names, and secret/runtime names are excluded. The entrypoint must identify one supplied `.py` file. No host-file argument, archive extraction, shell command, mount, environment map or Docker-option override is exposed to generated code. The controller does not discover or copy host files. T13 must stage reviewed checkout contents and implement scoped edits/checks and artifact collection.

## Actual isolation policy

Before dispatch, preflight requires a local named-pipe/Unix-socket Docker endpoint, a Linux engine, cgroup v2, memory/swap/CPU/PID controllers and seccomp support. It verifies the image's ID, label, non-root user, entrypoint and absence of declared volumes. After creating a container, the controller inspects its actual configuration and refuses to start it if it differs from policy.

| Boundary | Implemented policy |
| --- | --- |
| Filesystem | Read-only image root; no bind mounts, named volumes, devices or Docker socket |
| Job workspace | Fresh private `/work` tmpfs, 32 MiB; discarded with the container |
| Temporary storage | Private `/tmp` tmpfs, 8 MiB; `/dev/shm` limited to 8 MiB |
| Mount options | Work/tmp use `noexec,nosuid,nodev`; Python can still read and interpret source |
| Identity | UID/GID `10001:10001`; all Linux capabilities dropped; no new privileges; default Docker seccomp |
| Namespaces | Private network, PID, IPC and cgroup namespaces; no published ports |
| Network | `--network=none`; no external interface or metadata-service route |
| Memory | 128 MiB default, trusted configuration 64–512 MiB; swap disabled |
| CPU/processes | 0.5 CPU quota, 32 PIDs, 64 file descriptors, core dumps disabled |
| Time | 10-second default execution/start-attach deadline, trusted configuration 1–60 seconds; bounded control-command timeouts |
| Output | At most 65,536 combined captured stdout/stderr bytes; exceeding the configured cap stops the container |
| Credentials | No API environment forwarded; Docker-config proxy values explicitly cleared and inspected; generated-code environment reduced to fixed PATH/HOME/LANG/Python buffering values |
| Logs | Docker log driver disabled; retained output passes through best-effort secret redaction and is bounded again |

The trusted bootstrap validates JSON, creates files only in the empty workspace, then replaces itself with the Python job process. Source imports from `/work` are intentional. Generated programs may modify their own workspace and run child processes subject to the same kernel limits. They have no host shell or host credential access through the worker interface.

The controller reports the inspected container exit code, bounded stdout/stderr, image/container identities and cleanup confirmation. Statuses distinguish normal completion, code failure, timeout, cancellation, output overflow and an OOM kill. A successful process exit is evidence of local execution, not evidence of a PR, cloud change, or correctness beyond the tests actually run. Output remains untrusted data. These receipts are not yet wired into T10's simulation-only action reports.

## Cleanup and durable recovery

Normal exit, code failure, timeout, cancellation and controller exceptions all enter cleanup for the exact application-generated container name. Forced container removal also removes its processes and private tmpfs files. No broad Docker prune or recursive host deletion is performed. Cleanup failure raises `worker_cleanup_unconfirmed`; it is never presented as successful disposal. The downloaded base and built image remain available for later local jobs.

This is Linux container isolation using the host/VM kernel, not a separate VM per job or a proof against kernel vulnerabilities. On Docker Desktop the Linux kernel runs in its WSL2 VM. The Docker daemon and image are trusted infrastructure. [T14's durable development wrapper](development-recovery.md) records ownership before dispatch and reconciles exact containers/checkouts after controller loss or a machine restart when recovery is invoked. Raw worker calls retain ordinary single-shot cleanup; a Python `finally` block cannot guarantee cleanup after process death. Resource caps still apply while the daemon is running. No network, privileged, host-execution or unsandboxed fallback is available if Docker or a required control is missing.

## Verification

Normal tests remain offline and require no Docker credentials:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The separate integration directory is deliberately outside default discovery. Its checks require Docker explicitly; a missing image/runtime is an error, with no skipped isolation checks:

```powershell
$env:PDA_TEST_WORKER_IMAGE = docker image inspect personal-dev-agent-worker:t12 --format '{{.Id}}'
.\.venv\Scripts\python.exe -m unittest discover -s tests/integration -p test_worker_docker.py -v
```

The integration suite runs a generated source edit and unit test in a private workspace; verifies fresh subsequent jobs; checks unavailable host files, host credential environment and Docker socket; attempts external/metadata connections and root writes; verifies UID, capabilities and seccomp; exercises memory, process, CPU and storage caps; checks output flooding/redaction, failure output, deadlines and cancellation; and confirms each container is absent afterward.

Docker's [container runtime reference](https://docs.docker.com/engine/containers/run/) and [run options](https://docs.docker.com/reference/cli/docker/container/run/) describe the controls used here. The [Docker security model](https://docs.docker.com/engine/security/) explains the daemon and kernel trust boundary.

Verified on 21 October 2026 with Docker Desktop 4.95.0, Linux Engine 29.8.2, cgroup v2 and WSL2: all 145 offline tests passed under Windows UAC with zero skips, and all 10 real Docker integration tests passed with zero skips. The final worker CLI smoke test returned UID 10001, exit code zero and confirmed cleanup. The task-owned container inventory was empty afterward. The reviewed local image ID was `sha256:f2498fb5be44a7be2829f8eda2ce1165f21515629879cef24b7d4ae4ef4f6416`; rebuilds may produce a different immutable ID, which must be inspected before use. No AWS resources, live model calls or remote writes were used.
