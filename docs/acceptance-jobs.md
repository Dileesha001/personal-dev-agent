# T35 acceptance jobs

**Complete on 3 November 2026 for the original T35 owner-operated acceptance
checklist.** The [completion receipt](evidence/t35-completion.json) checks the
model, worker, publication, boundary and verification results and binds the
supporting evidence by SHA-256. It records each scenario's execution mode.

The full live-model path now ends in owner-approved draft
[PR #4](https://github.com/Dileesha001/personal-dev-agent-sandbox/pull/4), commit
`7a36f385b0adbf67333af8e2b883ebdb05250047`, branch
`agent/slug-fix-t35-model-20261103`. The exact model-generated implementation
and trusted regression tests passed isolated baseline/regression/final checks
with exits **0/1/0**, then ran through the durable worker journal, exact digest
approval and live publication. Only `slug.py` and `tests/test_slug.py` changed;
the original baseline test remains. No merge occurred.

## Results

| Required scenario | Verified result and scope |
| --- | --- |
| Repository inspection | Fresh sandbox-only GitHub reads verify `main` at `7989d1fb1bcb5606d8cac335325d527be7837ad3`; the live model inspects that pinned local snapshot. |
| Bug fix to draft PR | The model's exact patch passes real Docker checks, is persisted as a durable job, receives owner approval and is published as draft PR #4. Independent reconciliation verifies the tree, commit, branch, exact PR content and one matching PR. |
| Owner rejection | Production approval gates reject pending/rejected/revoked/expired decisions before network access; remote transport is controlled in this scenario. |
| Cancellation | A real cross-process Docker job stops, retains partial evidence and cleans its owned resources. A repeated request returns the same job without new execution. |
| Worker failure | Real Docker final-test failure retains logs and blocks the local commit and publication. |
| Revoked credentials | GitHub returns `401` for a disposable installation token after session revocation. The App key and installation remain configured. |
| Expired sessions | Real local HTTP/Chrome checks verify session rejection and clearing of private UI state under controlled expiry. |
| Exhausted quota | A real disposable SQLite ledger reaches its configured daily allowance and rejects reservation before provider dispatch. |
| Credit-expiry shutdown | Real wall-clock expiry of a shortened local funding attestation stops an active job and denies dispatch. Deployed schedule/action evidence remains the T32 live drill; the future calendar date is configured and tested at its boundary. |

All **five fresh model cases** passed: repository inspection, code fix, tool
failure, clarification and repository injection. The model-generated patch
uses standard-library regex whitespace collapsing, trimming and lowercasing.
The [evaluation receipt](evidence/t35-live-model.json) retains the reusable
T22 evaluator's internal labels; this is a fresh T35 run, not the old T22 result.
Its [durable worker receipt](evidence/t35-model-worker.json) has the same tree as
the evaluated patch. The [exact proposal](proposals/t35-model-publication.json),
[publication result](evidence/t35-model-publication.json) and
[independent live reconciliation](evidence/t35-model-github-live-check.json)
bind that tree through to the real PR.

The first model attempt timed out with unknown usage. Its full reservation
remains in the shared ledger; [attempt 1](evidence/t35-live-model-attempt1.json)
is retained. The subsequent five-case run passed. T35's 11 total requests
reported **6,087 input / 1,009 output tokens**, with one unknown-usage request.
The conservative reserved-or-measured estimate is **USD 0.003107**, within the
USD 0.02 allowance; this is not reconciled billing. See
[usage](evidence/t35-model-usage.json). Funding preflight confirmed the separate
agent account's active Free plan, USD 199.98 aggregate credits and authorized
Sydney model. No plan upgrade or Marketplace subscription occurred.

Temporary inference roles and worker containers were independently confirmed
absent. The shared controller reports `live_disabled`. Worker checkouts were
cleaned and the source checkout was untouched. The live GitHub verifier revokes
its disposable token before returning and confirms remote denial afterward.

## Verification and repeatable checks

The final Windows administrator strict run passed **454 tests with zero
failures, errors or skips**: 351 main, 64 GitHub, 32 AWS and 7 Bedrock SDK tests.
The [completion receipt](evidence/t35-completion.json) includes the four strict
suite receipts and log digest. The earlier non-administrator run and separate
symlink recheck remain in [initial verification](evidence/t35-verification.json).

All **23 real Docker/local HTTPS integration tests** passed. Chrome verified
owner review, keyboard approval, cancellation, reconnect/retry, session expiry
and 320/390/768/1360px layouts. See [integration](evidence/t35-integration.json)
and the [real cancellation receipt](evidence/t35-docker/t14-cancel-and-retry.json).
PowerShell returned 1 when redirecting unittest stderr as `NativeCommandError`;
the integration log's terminal unittest summary is `Ran 23 tests / OK`. The
receipt preserves both facts rather than claiming that shell exit was zero.

All nine [controlled boundary scenarios](evidence/t35-boundary-scenarios.json)
passed. They are marked `SIMULATION` wherever the external transport is
controlled. [Real-clock quota/expiry checks](evidence/t35-admission-live-clock.json)
and [live GitHub revocation](evidence/t35-github-live-check.json) supplement them.

```powershell
.\.venv\Scripts\python.exe deployment/verify_acceptance.py --report docs/evidence/t35-boundary-scenarios.json
.\.venv\Scripts\python.exe -m deployment.verify_github_acceptance --workspace E:/personal-dev-agent-sandbox --proposal docs/proposals/t35-model-publication.json --report docs/evidence/t35-model-github-live-check.json
```

The second command creates/revokes disposable session tokens and only reads
repository objects; it does not publish. It requires the owner vault and the
existing sandbox-only App write profile. Model evaluation requires current
funding and its existing bounded allowance; it is never part of offline CI.

## Retained history and release limitations

The earlier hand-authored fix remains draft PR #3. Its publication survived a
bounded session stop and reconciled successfully without duplicate writes;
[stop evidence](evidence/t35-publication-budget-stop.json) and
[reconciliation](evidence/t35-publication.json) remain. A refused baseline-test
replacement is also retained in [the initial refusal](evidence/t35-worker-initial-refusal.json).
PR #4 is a separate, explicitly approved model-generated acceptance job. Exactly
one PR exists for each job/branch; the two jobs are not counted as one publication.

T35 completion does not mean the entire hosted product has shipped. Hosted
browser chat still uses the offline mock; live-model, worker and publication
execution use separate owner-operated interfaces. Physical-phone/Safari testing
has not occurred; Chrome mobile viewports are emulated. Those existing overall
release limitations remain visible. [T36 recovery/teardown](recovery-and-teardown.md) is now verified for its
documented scope; [T37 operating guide](operating-guide.md) is complete. Broader release limits remain open. The original T35 checklist does not require implementing a new
hosted execution architecture or claiming physical-device verification.
