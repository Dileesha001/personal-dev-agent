# Controlled local edits and checks

T13 adds `DevelopmentService`, an explicit local interface for a selected Git repository, exact base commit, file scope and hash-bound patch. It creates a disposable checkout and local branch, applies reviewed file replacements, runs fixed checks in the T12 Docker boundary and returns a diff with evidence. It makes no GitHub requests and publishes nothing. Offline chat and the simulated connector remain separate; this interface does not enable live model or browser execution.

## Run the local rehearsal

Build the version-2 worker image from its small reviewed context:

```powershell
docker build --network=none -f deployment/worker/Dockerfile -t personal-dev-agent-worker:t13 deployment/worker
$workerImage = docker image inspect personal-dev-agent-worker:t13 --format '{{.Id}}'
.\.venv\Scripts\python.exe -m personal_dev_agent.worker.rehearsal --image $workerImage
```

This command creates a local deterministic slug fixture in a temporary Git repository. It records a passing baseline, appends the six behavior-table cases from T02, observes failures on the original implementation, applies the scoped fix, and runs passing final checks. Each phase uses a fresh container. It prints the complete JSON report after cleaning the checkout, local branch and containers. The printed report can be saved by the caller; it is not yet a durable resumable chat job.

The [saved rehearsal evidence](evidence/t13-slug-rehearsal.json) contains actual local receipts, interpreter/container/image identities, failure output, final output, file hashes and the two-file Git diff. It is evidence of local execution only. The remote sandbox fixture and GitHub publication are still unverified.

## Application interface

The example below demonstrates the single-shot executor. For saved jobs, stable-request retries, cancellation from another process and crash cleanup, use [the T14 durable wrapper](development-recovery.md) with the same plan arguments through `submit(request_id=..., **plan)`.

```python
from pathlib import Path
from personal_dev_agent.config import Settings
from personal_dev_agent.worker import DockerWorker
from personal_dev_agent.worker.development import (
    DevelopmentService, FileEdit, content_digest,
)

settings = Settings(
    workspace=Path(selected_local_repository),
    repositories=frozenset({"owner/sandbox"}),
)
service = DevelopmentService(settings, DockerWorker(reviewed_image_id))
result = service.run(
    repository="owner/sandbox",
    base_sha=verified_full_commit_sha,
    read_paths=("slug.py", "tests/test_slug.py"),
    write_paths=frozenset({"slug.py"}),
    edits=(FileEdit("slug.py", content_digest(original_source), fixed_source),),
)
report = result.report
```

The repository label must match the configured allowlist, and the source root is exactly `Settings.workspace`. This is a local binding, not verification of a remote GitHub repository ID; T15–T18 own remote identity and writes. Only full 40/64-character lowercase commit IDs are accepted, and the object must be an existing commit. Floating names such as `HEAD` and branch names are rejected.

Read scope is an explicit tuple of at most 90 paths; write scope is a frozen set of at most 30 paths. Paths must pass the worker's traversal, reserved-name and secret/runtime exclusions. Existing edit targets must also be selected for reading, preventing an unread existing file from being overwritten as a supposed addition. Only selected ordinary UTF-8 Git blobs are sent to the worker. Symlinks and submodules cannot become checkout inputs. Source or patch text altered by the secret-redaction pass is rejected rather than silently executing transformed code.

`FileEdit` is an exact full-file patch: the SHA-256 must match the current staged UTF-8 content, `expected_sha256=None` means a new file, and `content=None` means deletion. Stale hashes, repeated edit targets and paths outside write scope fail before checks. Optional `regression_edits` are applied before final `edits`; they may only add tests. Existing test text must remain an exact prefix, and test deletion is denied. This structural guard and test counts do not prove that appended test code preserves test semantics; the owner must review the actual tests and diff before any later publication.

## Git and execution boundaries

The source working tree, index, branch and refs are not edited. Jobs read committed blobs at the requested base, so dirty/staged source changes are neither discarded nor included implicitly. A private local clone uses `--no-checkout --local --no-hardlinks`, with an empty template/hooks directory. It has no shared object store or host worktree link. Git metadata is bounded to 256 MiB/10,000 entries; reparse points, symlinks and external object alternates are rejected. Git commands disable hooks, fsmonitor, automatic maintenance, global/system configuration and lazy fetching; protocol policy permits only local file transport. Git transport helpers, project filters, text conversions and source scripts are not run.

A per-job `agent/local-<job-id>` branch and index start at the full base tree. Only selected files are materialized as needed, and only validated changed paths are staged with raw Git blob operations. The final index's changed path set must exactly match the patch. Unselected base-tree entries remain unchanged. On success a local commit/tree identity and full Git diff are recorded, then the temporary checkout and its branch are disposed. The recorded commit/branch identities describe this completed local operation; they are not retained branches or published refs. The patch and final file contents remain available in the returned report for review and future publication work.

Generated code never executes in that host checkout. Only selected text files cross the JSON pipe into a private worker tmpfs. No `.git` directory, host mount, host environment or provider/connector credential is forwarded. No dependency installation, arbitrary shell command, custom test command, user-selected executable or network access is exposed.

The sole check operation is the equivalent of:

```text
python -m unittest discover -s tests -v
```

The worker uses its fixed `/usr/local/bin/python` with isolated startup and bytecode disabled. It imports the standard-library unittest runner before adding `/work` for source imports, so a repository `unittest.py` cannot replace the runner. The interpreter version is probed separately before tests. All T12 resource, network, privilege and output controls still apply. Git commands have bounded timeouts; the job deadline is checked between phases and bounds subsequent Git calls and worker execution limits.

Baseline and final checks must exit zero and report nonzero test counts. Counts must not drop between phases. An optional regression phase must fail with exit code one before the final fix is tested. Reported counts and test output are untrusted diagnostic text; they do not establish correctness independently of review. Failures, timeout/output/resource stops, missing artifacts and scope violations prevent a success commit while retaining completed check logs.

## Artifact collection and evidence

Version-2 check jobs use a trusted idle bootstrap as container PID 1. Tests execute through Docker exec, whose exit status is captured separately. After tests finish, an image-owned collector stops remaining test descendants in that private PID namespace and reads the still-mounted workspace. Docker's archive API does not expose these tmpfs contents, so it is not used to collect the workspace.

The collector emits bounded tar **data**; the host never extracts it. The host independently validates names and types and accepts only ordinary UTF-8 file contents, at most 100 files, 65,536 bytes per file, 1 MiB combined content and 2 MiB encoded archive. Duplicate paths, links, FIFOs, unsafe names, invalid encodings and oversized output are rejected. The returned file map must exactly equal the supplied phase snapshot: tests cannot silently rewrite source/tests or add other files to the accepted patch. Host staging always uses the separately validated patch, never archive extraction or a worker-selected host path.

The immutable JSON result separates overall status, each check's actual process outcome and the publication state (`not_published`). It includes timestamps, base SHA, local branch/commit/tree identities, selected scopes, bounded redacted logs, interpreter/image/container identities, source snapshot digests, changed-file hashes and contents, the diff and patch digest, and receipt IDs linking the patch to its checks. Reading `result.report` returns a fresh object.

These local development receipts are separate from T10's simulation-only model action report. Model prose cannot promote them to remote work or authorize publishing. The single-shot caller must retain the returned report if needed; [T14's durable wrapper](development-recovery.md) saves evidence, prevents duplicate requests and recovers owned resources without replaying uncertain execution. Cleanup failure is explicit. A normal exit, failed check or rejected artifact still cleans its exact containers and private host checkout.

## Verification

```powershell
# Offline Git/policy/parser tests; use Windows administrator permission for the real symlink check.
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Actual container execution; missing Docker/image is an error, not a skipped test.
$env:PDA_TEST_WORKER_IMAGE = $workerImage
.\.venv\Scripts\python.exe -m unittest discover -s tests/integration -v
```

Coverage includes dirty/staged source preservation, exact-base and patch hashes, real local Git branch/commit/diff creation, scoped addition/modification/deletion, baseline/regression/final outcomes, missing test coverage, hostile archive schemas, links and special files, background descendants, runner shadowing, out-of-scope test writes, and host/credential/network denial. Source execution remains inside the Linux Docker boundary described in the [worker guide](isolated-worker.md). Git's [clone reference](https://git-scm.com/docs/git-clone.html) documents the local-copy/no-hardlink behavior and its concurrent-source caveat; source Git administration must remain trusted while a job is prepared.

Verified on 21 October 2026: all 161 offline tests passed under Windows UAC with no skips, and all 18 real Docker integration checks passed with no skips. The final saved rehearsal reports check exit codes 0/1/0 and test counts 1/2/2; three failing regression subcases were observed before the fix. Receipt hashes and the patch digest were independently checked after saving. All task-owned containers were absent afterward. Verified version-2 image ID: `sha256:cf0a63ebcf8d7dca84ad556ceeb77d05701998812c3ce6c503c7c3224caa702c`.
