# Scoped GitHub repository reads

T16 supplies `RepositoryReader`, `GitHubReadConnector`, and an explicit owner-operated CLI. These make real GitHub API reads; the offline chat/model loop continues to use `FakeConnector`. There is no live HTTP endpoint, automatic model dispatch, repository write operation, worker credential forwarding or live model call.

## Enable the read profile

The existing private App `thea-the-agent` (5407309), owner `Dileesha001` (181053167), installation 173658251 and private sandbox repository 1418471514 are pinned. The source repository remains excluded. In the App's [permission settings](https://github.com/settings/apps/thea-the-agent/permissions), request exactly Metadata, Contents, Issues and Pull requests **read-only**. All other permissions and events remain absent; keep webhooks disabled. The owner must accept the new permissions for the [existing installation](https://github.com/settings/installations/173658251), retaining **Only selected repositories → personal-dev-agent-sandbox**. Do not create another App or replace the key.

T15's saved metadata-only verification is historical evidence. Its default verifier deliberately refuses the expanded read profile; use `--read-permissions` for this profile:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.github.setup --verify --read-permissions --report .setup-temp/t16-auth-check.json
```

No automatic permission change exists. Until the App and installation both have the exact profile, reads fail closed. Any write permission, extra selected repository, changed immutable identity, suspended installation or accessible excluded source repository prevents a session.

## Owner-operated commands

Signing dependencies and the existing Windows current-user DPAPI vault are shared with [T15](github-authentication.md). Run from the project root with the trusted backend interpreter:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.github.reads inspect_repository
.\.venv\Scripts\python.exe -m personal_dev_agent.github.reads list_branches
.\.venv\Scripts\python.exe -m personal_dev_agent.github.reads read_file --path slug.py --revision EXACT_40_CHARACTER_COMMIT_SHA
.\.venv\Scripts\python.exe -m personal_dev_agent.github.reads list_issues
.\.venv\Scripts\python.exe -m personal_dev_agent.github.reads read_issue --number 1
.\.venv\Scripts\python.exe -m personal_dev_agent.github.reads list_pull_requests
.\.venv\Scripts\python.exe -m personal_dev_agent.github.reads read_pull_request --number 1
```

Use a SHA returned by `list_branches`; branch names cannot select a moving file revision. A trusted caller can use `with RepositoryReader(credential) as reader:` for several operations in one bounded session. `GitHubReadConnector.execute(name, arguments)` accepts only the operations above, exact operation fields and the pinned repository name. It does not implement `create_draft_pr` or arbitrary URLs/HTTP requests.

Every session verifies the App, installation, complete repository selection and private repository identity, including a denied metadata probe of the explicitly excluded source repository. It then mints a separate sandbox-ID-bound read token; each operation rechecks repository identity. All three temporary tokens are revoked, including on a failed operation. A failed revocation prevents success. No token or private key is written to reports or forwarded to the worker. A network failure during token minting/revocation can leave an unknown or unrevoked token until GitHub's expiry; a failed session is never evidence of successful revocation.

## Data and execution bounds

Files use Git tree/blob reads at the exact commit. Each path component is checked; symlinks and submodules are rejected rather than followed. Secret/runtime names reuse the local reader's exclusion lists. Traversal, URL escapes and query injection are refused. Only regular UTF-8 text without NUL bytes is returned, with a 65,536-byte input ceiling and 16,384-byte returned-file ceiling. Git blob SHA-1 and SHA-256 evidence are checked/recorded before best-effort secret redaction. A file above the output limit fails explicitly instead of returning a misleading partial file.

Lists fetch 100 items per page, up to 500 items, and probe the next page when needed. Exceeding the cap fails explicitly; results are never represented as complete after silent truncation. Pagination constructs fixed endpoint queries, never follows server-provided links or download URLs, and never forwards credentials to another host. Each response is capped at 512 KiB by the transport. Sessions allow at most 80 read requests and 120 seconds, with cancellation between requests and a 10-second transport timeout; authentication and revocation are separate bounded control requests. Cleanup proceeds after cancellation/deadline. Result JSON is capped at 128 KiB; individual issue/PR text fields at 16 KiB.

Issue lists exclude PR entries returned by GitHub's issues endpoint. Issue detail includes comments. PR detail includes base/head SHAs, safe changed-file summaries, conversation comments and review comments. Fork head repositories are treated as data and never fetched; the base repository must match the sandbox identity. Secret file names are excluded with an explicit excluded-file count. Patches and download URLs are not returned. All outputs carry `untrusted_data: true`: text in issues, code or comments cannot approve actions or change scope. Best-effort redaction does not guarantee removal of every possible secret.

HTTP 401 yields `github_credentials_revoked_or_expired`; HTTP 404 yields `github_resource_missing_or_private` without revealing whether a private resource exists. HTTP 403 yields `github_read_access_denied`, except recognized primary/secondary rate-limit headers; HTTP 429 and recognized rate limits yield `github_rate_limited`. The connector does not sleep, retry automatically or fall back to a human `gh` token. Stop and retry deliberately after access/rate-limit recovery. Transport failures, malformed responses, incomplete trees and exhausted bounds fail closed.

## Verification

On 22 October 2026, all **39 dedicated GitHub security/read tests passed with zero failures, errors or skips**, including the real Windows DPAPI check outside the restricted shell. The [saved security result](evidence/t16-security-checks.json) records the exact test count and local log digest. After the owner approved the installation's read permissions, [live verification](evidence/t16-github-reads.json) passed: exact private sandbox identity/selection, excluded-source denial, metadata, two branches, one hash-verified pinned file, an empty standalone-issue list, one existing PR and its detail/comments/file summary. All three temporary tokens were revoked. Standalone issue detail, pagination and error paths are covered offline. The initial live check rejected an App/installation permission mismatch before creating an installation token; the owner then accepted the separate installation permission request. No repository content was changed by these checks.

The dedicated suite is offline and exercises signing, DPAPI, authentication boundaries, pagination, revocation, scope drift, pinned file integrity, link/secret-path rejection, safe error mapping, redaction, cancellation/bounds, PR context and read-only connector dispatch:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests/github -v
```

An owner-authorized live check saves only identifiers, counts and a file hash receipt, without repository text:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.github.verify_reads --report docs/evidence/t16-github-reads.json
```

It reads metadata, branches, issues and PR lists; reads a small permitted root file if one exists; and reads issue/PR detail when corresponding records exist. Empty repositories/lists remain explicit in evidence and do not imply live detail coverage. Offline fixtures cover those detail/error paths. No fixture is created or repository content changed by the verification command. Completion status and measured results belong in the [task checklist](task-list.md).

Endpoint behavior follows GitHub's [Git database API](https://docs.github.com/en/rest/git), [issues API](https://docs.github.com/en/rest/issues), [pull requests API](https://docs.github.com/en/rest/pulls), and [pagination guide](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api).
