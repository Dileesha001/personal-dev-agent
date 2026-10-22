# Separate live-publication prototype (T17/T18 acceptance pending)

`publication_live.PublicationService` and `python -m personal_dev_agent.github.publish_live` implement a separate owner-operated prototype for completed durable worker jobs. The concurrently developed `publisher.py`, `publication_plan.py` and `publication_store.py` are independent and have not been consolidated with this prototype, at the owner's request. This interface is separate from chat, HTTP and model tools. The local OS account provides the owner boundary; it is unsuitable for exposure as an unauthenticated remote service. T17 is not complete until live acceptance passes.

The implementation supports adding and modifying bounded text files, creating Git objects, creating one unused `agent/` branch and opening one draft PR. File deletion, existing-branch updates, force pushes, merges, PR updates and repository settings have no publication operation. `.github/` changes and secret/runtime paths are refused. The first release's narrower per-job file scope still applies.

## Exact preparation and approval

Preparation loads a completed report from the owner-scoped `DevelopmentJournal`; a caller cannot supply a purported worker report. It requires isolated baseline/final success, any recorded regression failure, check-receipt digests, nondecreasing test counts, pinned image identities, confirmed cleanup, approved file scope and matching content/diff hashes. Settings normalize repository names to lowercase; both that exact pinned label and its display spelling are accepted. Remote identity checks still use the immutable repository ID.

Read-only preparation verifies repository identity, exact base SHA, absent head branch/PR, original file hashes and regular-file modes. It stores the complete diff, replacement text, resulting worker tree SHA, check receipts, commit message/date/identity, deterministic commit SHA, branch and complete PR text. The generated PR body includes validation receipt IDs and a unique publication marker. The remote commit uses the reviewed worker tree and the exact remote base as its parent; its author/date/message intentionally differ from the disposable worker commit.

The persisted approval binds the owner, job, live mode, policy, App/installation/repository IDs, permission profile, approval round, expiry and full structured-plan digest. Approval expires after 15 minutes. `approve`, `reject` and `revoke` require the displayed digest; execution cannot authorize itself. `renew` explicitly creates a pending review round with a new digest and 15-minute expiry, preserving all dispatch records. It requires another owner decision and cannot replay a completed step.

Example using the same workspace and state path that hold the durable job:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.github.publish_live prepare --job JOB_ID --base-branch BASE_BRANCH --head-branch agent/slug-fix-JOB_ID --title "Fix whitespace handling in make_slug" --body-file .setup-temp/pr-body.md --message "Fix whitespace handling in make_slug"
.\.venv\Scripts\python.exe -m personal_dev_agent.github.publish_live review --publication PUBLICATION_ID
.\.venv\Scripts\python.exe -m personal_dev_agent.github.publish_live approve --publication PUBLICATION_ID --digest DISPLAYED_DIGEST
.\.venv\Scripts\python.exe -m personal_dev_agent.github.publish_live execute --publication PUBLICATION_ID
```

`--state-path` selects the normal agent state path, from which the development-journal filename is derived. `--workspace` must match the worker job's local workspace. The publication CLI does not read dotenv files or inherit a human `gh` token.

## Permission gate

No App setting or installation permission was changed during this implementation. Live execution requires the owner to approve exactly Metadata read, Issues read, Contents write and Pull requests write on the existing sandbox-only App installation. Authentication refuses any additional repository, permission, event, changed identity or accessible excluded source repository. Ordinary read CLI commands continue requiring the T16 read-only profile and deliberately reject expanded permissions. After an owner-authorized upgrade, use `prepare --write-profile` for preparation reads under the explicit publication profile. This flag itself grants no permission or write approval.

The expanded profile is not enabled by application feature flags. The App key remains in its existing current-user vault; tokens remain in trusted host memory and are revoked after sessions. Workers receive no GitHub credentials or network access. Failed revocation prevents a successful return, even if the journal already records a confirmed publication.

## Dispatch, interruption and evidence

Execution acquires an OS-backed publication lock and commits an uncertain intent before each POST. It checks approval, cancellation, the current worker report, repository identity, base SHA and branch expectations before writes. GitHub's create-ref operation provides the absent-branch guard; no reference-update endpoint exists. Returned tree/commit identities must match the reviewed worker tree and locally calculated commit SHA. A mismatch stops before later steps.

Each successful response is verified by a subsequent read. Stored successes are revalidated on repeat execution. After interruption, a recorded intent can only be reconciled against its exact expected object, reference or PR: it is never automatically POSTed again. A missing or ambiguous result requires owner investigation. A returned PR number/URL is retained as uncertain evidence if a follow-up read fails. PR reconciliation checks a unique result, exact repository identities for base/head, SHA/ref, title/body, canonical URL, open state and draft status. A unique marker is part of the approved body. There is no automatic rollback of published objects, branches or PRs.

Read sessions retain T16's request/time/output limits, with the four fixed publication endpoints added to the separate publication session. Network requests have fixed-host transport, disabled redirects/proxies and bounded responses. Every review, decision and per-step state transition records its timestamp and plan digest. The report retains branch/commit/PR identities and URLs in the owner-scoped journal. Browser approvals and automatic model/worker integration remain later work.

There is a small unavoidable interval between a remote precondition read and a write. Changes after that read are detected by response/follow-up validation, but already-created remote effects cannot be undone by a local approval check. A lost network response is not proof of failure. No exactly-once network-delivery claim is made.

## Verification and remaining live work

On 22 October 2026, all 22 new offline publication tests passed. They cover full publication, repeated requests/restart, lost responses at all four write steps, absent uncertain objects, expiry/rejection/revocation/renewal, owner/digest/worker bindings, cancellation, concurrent-controller exclusion, repository/permission/base/branch drift, object/PR mismatch, returned-URL retention, revocation failure, excluded paths and a commit-ID cross-check against real Git. Existing GitHub authentication/read coverage is retained. The final aggregate result is recorded in [T17 security evidence](evidence/t17-security-checks.json).

The read-only live inspection found base `main` at `bf39e28b04a8e6c866629135f13601e98bad8dd6`, with neither required fixture path present. The [separate fixture setup proposal](proposals/t17-slug-fixture.md) includes an exact two-file patch and a passing real Docker baseline receipt. It has not been published. The normal worker publication path requires existing baseline tests and does not pretend this fixture setup is a completed development job.

Remaining: owner review of fixture setup and the exact App permission upgrade; fixture preparation through a separately reviewed setup operation; real sandbox worker regression/fix run; exact publication approval; live branch/commit/draft-PR and retry verification. Draft PR availability must be verified on the current private-repository plan; failure must stop without substituting a ready PR, making the repository public or purchasing a plan. T18's complete boundary acceptance remains pending.

API behavior was checked against GitHub's official [tree](https://docs.github.com/en/rest/git/trees), [commit](https://docs.github.com/en/rest/git/commits), [reference](https://docs.github.com/en/rest/git/refs), and [pull-request](https://docs.github.com/en/rest/pulls/pulls) documentation.
