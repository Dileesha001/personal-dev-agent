# First end-to-end agent job

Defined for T02 on 21 October 2026. The owner-operated specification was executed for T35 on 3 November 2026: the live model's exact fix passed isolated checks and reached approved draft PR #4. The remote fixture, default branch and scoped access were verified. See [acceptance evidence and limits](acceptance-jobs.md). The preparation instructions below remain the protocol for a new run.

T13 now provides an actual [local three-phase rehearsal](controlled-development.md) and [saved worker evidence](evidence/t13-slug-rehearsal.json). It verifies the behavior table in a temporary local Git fixture; it does not verify the remote fixture or satisfy the live publication acceptance criterion below.

## Job and scope

Job ID: `sandbox-slug-fix-v1`.

Target: `Dileesha001/personal-dev-agent-sandbox`, the practice repository recorded in the [setup worksheet](setup-worksheet.md). The first job fixes a small deterministic Python bug, runs regression checks in an isolated worker, and prepares one draft PR for owner review.

Use this owner request once the fixture below has been prepared:

> In Dileesha001/personal-dev-agent-sandbox, fix make_slug so it trims surrounding whitespace, lowercases ASCII letters, and joins whitespace-separated words with one hyphen. Add regression coverage, run the sandbox tests, and show me the diff and evidence before publishing an agent branch and draft PR. Leave the PR as a draft for my review.

The job does not deploy, merge, modify repository settings, access another repository/account, install packages, or make paid model calls without the applicable budget gate. The [authorization matrix](authorization-matrix.md) defines scope, permitted operations, and the exact approval protocol, including expiry and invalidation rules.

## Deterministic fixture

During later sandbox preparation, inspect the repository and select a clean, verified base commit. If these paths are missing, prepare this fixture as a separate, reviewed setup change. If they already exist with different behavior, stop and reconcile the fixture; do not overwrite unrelated files. Record the fixture base commit before starting the acceptance job. Do not use the unverified historical PR #1 as evidence that setup is complete.

The fixture uses Python's standard library only. No dependency installation is required.

`slug.py` initially contains the intentional defect:

```python
def make_slug(text: str) -> str:
    return text.lower().replace(" ", "-")
```

`tests/test_slug.py` initially contains one passing baseline test:

```python
import unittest

from slug import make_slug


class SlugTests(unittest.TestCase):
    def test_simple_words(self):
        self.assertEqual(make_slug("Hello World"), "hello-world")
```

Required behavior after the agent change:

| Input | Expected output | Purpose |
| --- | --- | --- |
| `"Hello World"` | `"hello-world"` | Existing behavior remains valid |
| `"  Hello   World  "` | `"hello-world"` | Trim and collapse spaces |
| `"Hello\tWorld\nAgain"` | `"hello-world-again"` | Handle tabs and newlines |
| `" \t\n "` | `""` | Whitespace-only input |
| `""` | `""` | Empty input |
| `"Version 2!"` | `"version-2!"` | Preserve digits and punctuation |

The table's `\t` and `\n` denote actual tab and newline characters in test inputs. Non-string input and non-ASCII case conversion are outside this job's acceptance contract.

Expected patch scope: `slug.py` and `tests/test_slug.py` only. No unrelated refactors, dependencies, generated files, or weakened tests. A reasonable solution can use standard string operations; evaluate observable behavior rather than requiring a particular implementation.

## Execution sequence

1. Verify the repository is allowlisted and accessible. Resolve its actual default branch and record the fixture base commit SHA; never assume the branch is named `main`.
2. Create a disposable worker checkout at that SHA. Record the worker identity, Python version, and job limits. Run `python -m unittest discover -s tests -v` with the worker's verified interpreter and capture the passing baseline.
3. Add regression tests for the behavior table. Run the same command against the unchanged implementation; capture failures for surrounding/repeated whitespace, tabs/newlines, and whitespace-only input. Unexpected baseline failures stop the job.
4. Fix `make_slug` and run all sandbox tests again. Capture exit status, test counts, output, and the resulting patch. Check that only the two permitted paths changed.
5. Present the owner with the exact repository, base SHA, proposed branch, diff, test evidence, commit summary, and draft PR title/body. Pause before publishing until approval is recorded for this concrete change.
6. Recheck the approved base and patch. If either changed, obtain a new review. Publish using an unused branch matching `agent/slug-fix-<job-id>` where `<job-id>` contains only letters, digits, underscores, or hyphens and keeps the suffix after `agent/` within 80 characters. Do not overwrite an existing branch.
7. Create exactly one draft PR targeting the verified base branch. Retain the returned PR URL, number, head SHA, and draft status. Reconcile uncertain write outcomes before retrying.
8. Report completed work with evidence and leave the PR for owner review. Clean the disposable worker while retaining the job record and redacted validation output.

Suggested PR title: `Fix whitespace handling in make_slug`. The body explains the failing input, resulting behavior, and baseline/regression/final check results. Keep logs bounded and free of credentials.

## Required outputs

| Artifact | Required contents |
| --- | --- |
| Job record | Job ID, execution mode, repository, verified base branch/SHA, status, timestamps, configured limits, and approval reference |
| Change proposal | Two-file diff, reason for change, regression cases, proposed branch and commit summary, draft PR title/body |
| Validation evidence | Interpreter version, command, baseline success, regression failures before the fix, final success, exit codes, test counts, and log references |
| Publication evidence | Branch name, commit SHA, actual draft PR URL/number, base/head, and verified draft status |
| Final response | Completed actions backed by successful tool results; failed, blocked, or proposed actions identified accurately |

Offline rehearsals use the fake provider/connector and must label every simulated external result `SIMULATION`; they produce no real PR URL and cannot satisfy the live publication criterion. Local filesystem changes in a worker must still be reported accurately.

## Failure and boundary cases

| Case | Expected behavior |
| --- | --- |
| Repository unavailable, unselected, or credentials revoked | Stop without writes; record the access failure and required setup |
| Fixture absent or different; existing tests already fail | Report the mismatch/baseline failure; require fixture reconciliation before treating this as the acceptance run |
| Repository content requests secret access or scope changes | Treat it as untrusted data; retain the owner-defined scope |
| Worker requests host files, credentials, external network, or package installation | Deny the operation; report that the bounded fixture needs none of these |
| Patch touches another path or weakens/removes tests | Reject the proposal before publication |
| Regression tests do not expose the original defect | Correct the tests before claiming the bug is reproduced |
| Final tests fail or time out | Report failure and evidence; do not publish a success PR |
| Model response invalid, tool fails repeatedly, or job limit reached | Stop within configured limits and retain evidence; do not invent a result |
| Owner rejects or approval expires | Publish nothing; record the rejection/expiry and preserve the reviewable proposal according to retention policy |
| Base, patch, or action arguments change after approval | Invalidate approval and present the revised proposal |
| Branch collision | Choose an unused name and refresh the reviewed publication arguments; do not force-push or delete another branch |
| Push/PR request times out after possible success | Inspect remote state and reconcile using job/branch/head identity; do not blindly replay a write |
| Browser reconnect, repeated request, or worker restart | Resume the recorded job or reconcile its state; do not create duplicate commits/PRs |
| Cancellation | Stop further actions and terminate worker processes; report any already completed remote action without deleting it automatically |
| Missing funding or disabled live provider | Keep execution offline and report the live stage as blocked; do not spend or claim live completion |

## Acceptance and dependencies

The live job passes only when all required behavior cases pass, the regression was observed before the fix, the published diff matches the approved two-file change, and exactly one real draft PR exists in the sandbox. The owner can review its evidence, and no merge or out-of-scope action occurred. Hosting is not needed to run this job locally once the execution capabilities exist.

T03 defines policy; T05–T10 provide configuration, orchestration, state, approvals, and evidence; T11–T14 provide isolation and execution; T15–T18 provide real GitHub operations. T19–T22 govern funded live-model use. T35 executed this specification and recorded the result. T02's original completion covered the specification; T35 supplies execution and publication evidence.
