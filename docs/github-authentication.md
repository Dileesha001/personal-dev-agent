# Private sandbox GitHub App

T16 adds a separately verified read-only permission profile and [repository read interface](github-reads.md). The metadata-only setup and verification below describe T15's original profile. After the owner approves the T16 profile, use `--verify --read-permissions` instead of the metadata-only verifier; neither profile permits repository writes.

T15 implements an explicit backend authentication interface separate from chat, the worker and the human `gh` login. The owner registered the private App through the prepared manifest, selected only the sandbox, and the live scope check passed on 21 October 2026. The [saved verification](evidence/t15-github-auth.json) contains identifiers and outcomes only.

## Permission boundary

The pinned owner is `Dileesha001` (user ID `181053167`). The only permitted repository is `Dileesha001/personal-dev-agent-sandbox` (repository ID `1418471514`), verified private through the human setup login on 21 October 2026. The source repository is excluded from the App installation. AWS credentials, accounts and permissions are not involved in this task.

The App requests **Metadata: read-only**, with no code, issues, pull requests, Actions, workflow, administration, organization or account permissions. It is private to its owner, does not request OAuth user authorization, subscribes to no events and has webhooks disabled. GitHub recommends [minimum required permissions](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app); metadata is sufficient for T15 identity checks. T16 must implement and test reads before a separately reviewed permission change enables them. T17/T18 must implement publication/approval boundaries before write permissions are requested. Local Git edits do not justify remote write access.

## Local setup

Install the optional, locked signing dependencies; offline mode needs no extras:

```powershell
.\.venv\Scripts\uv.exe sync --locked --extra github
.\.venv\Scripts\python.exe -m personal_dev_agent.github.setup --workspace E:\personal-dev-agent --report .setup-temp/t15-setup-status.json
```

Open the printed `127.0.0.1` capability URL on this PC. The page displays the exact intended access. Its button submits a [GitHub App manifest](https://docs.github.com/en/apps/sharing-github-apps/registering-a-github-app-from-a-manifest) to GitHub for the owner's review. Confirm the owning account, private visibility and metadata-only access before creating it. Log in or satisfy MFA yourself if GitHub asks. Then choose **Only select repositories → personal-dev-agent-sandbox** on the installation page. Return to the local page and click **Verify installation and revoke test tokens**.

The temporary server binds only IPv4 loopback, lasts at most 30 minutes, validates the exact Host, callback state, single-use conversion code and verification POST origin/state, and suppresses HTTP logging. It uses no cookies or browser credential storage. The GitHub conversion code and returned credentials never appear in reports or chat. The local setup URL is temporary; do not share it. Setup is a separate command, not an endpoint exposed by the chat preview.

If registration succeeds but installation is not yet verified, restart the same command: it loads the existing vault and returns to installation verification instead of registering another App. Expired sessions require a new setup session. An uncertain conversion is never replayed automatically. A key-storage failure after registration requires review in GitHub App settings and a deliberate recovery/rotation; do not repeatedly register new Apps. Existing vault contents are never silently overwritten.

## Credential storage and verification

The backend stores only the App ID, client ID and RSA private key in `%LOCALAPPDATA%\PersonalDevAgent\github\app.dpapi`, outside the workspace. Windows DPAPI encrypts it for the current Windows user, without machine-wide scope or a project-stored encryption key. A protected directory DACL grants that user's SID access. The App's unused OAuth client secret and webhook secret are discarded. The plaintext private key never enters a file, process argument, environment variable, Git remote, report or worker payload. Linked/reparse/hardlinked vault paths are refused, and `*.dpapi` is also ignored by Git and denied by workspace/worker path policy.

The vault protects storage at rest, not against compromise of the same Windows user, an administrator or the credential-bearing backend. Use a trusted PC and retain account MFA. Do not copy this user-bound vault to another machine as a backup strategy; plan key rotation/reinstallation for migration. Hosted secret storage and an isolated runtime identity remain deployment work. The verifier never reads or falls back to the human CLI token.

The signer uses the locked `cryptography` dependency for RS256 JWTs with a short lifetime. HTTPS requests are fixed to `api.github.com`, with certificate verification, no inherited proxies/cookies, no redirects, bounded response sizes/timeouts and fixed safe error codes. App tokens remain in backend memory. The verifier checks App/owner identity, exact metadata-only permissions, no events, one active owner installation and `repository_selection=selected`. It mints a repository-ID-bound token and a separate metadata-only selection-audit token to ensure that the complete installation contains exactly the sandbox, not merely that one narrowed token does. Both are revoked even on validation failure; a failed revocation prevents a successful report. Tokens otherwise expire within GitHub's one-hour limit. No token is printed or stored.

The sandbox's immutable ID, owner, name and private visibility are rechecked. A metadata request to the explicitly excluded private source repository must return 404. No write probe, code read or repository mutation is made. Installation or permission drift fails closed; this verification does not enable chat or change the disabled execution flags. Installation tokens are treated as opaque strings: GitHub's [2026 token format change](https://github.blog/changelog/2026-05-15-github-app-installation-tokens-per-request-override-header/) introduced longer JWT-shaped values; validation and redaction support them without inspecting their payloads.

Recheck after installation changes, revocation or key rotation:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent.github.setup --verify --report docs/evidence/t15-github-auth.json
```

Only that successful, redacted report is completion evidence. Suspend or uninstall the App in GitHub to revoke installation access; remove a compromised key from App settings and generate a replacement through a reviewed recovery process. Do not delete the local vault before understanding the installed App's state. No automated destructive account controls are provided.

## Verification

Reverified on 22 October 2026: all 16 dedicated offline security tests passed with no skips outside the restricted shell, including the real current-user DPAPI check. The live scope check passed again and refreshed [the saved verification](evidence/t15-github-auth.json): the same App and installation select exactly the private sandbox with metadata read-only, the excluded source repository is denied, and both verification tokens were revoked. One initial live attempt returned `github_transport_failed`; the subsequent attempt succeeded. T15 remains complete; repository content reads and publication remain T16–T18 work.

Run the dedicated offline security suite with the optional extra installed:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests/github -v
```

It tests real RSA signature verification and Windows DPAPI round trips/tampering, exact owner/repository/installation permissions, extra selected repositories, token revocation on failure, excluded-source denial, callback replay/CSRF/Host controls, credential redaction and vault-path exclusions. It makes no GitHub calls. Restricted shells may require permission to access the current-user DPAPI profile; an encryption failure is not skipped. This explicit Windows suite is separate from the dependency-free offline suite and real Docker suite.

All **16 dedicated security tests passed without skips** on 21 October 2026. The full **181-test baseline suite** also passed under Windows UAC with no skips after the final changes; [verification summary](evidence/t15-security-checks.json). Live verification confirmed App `5407309` (`thea-the-agent`), installation `173658251`, exactly one selected private repository `1418471514`, metadata read-only and denial of the private source repository. Both tokens from the successful verification run were revoked before evidence was saved. Initial all-repository selection was rejected and corrected by the owner. The first live token exposed an overly strict legacy format check; it was corrected and covered by the long-token/header-injection/redaction regression test. Neither keys nor token values were printed or written to reports. The one-time setup listener was stopped after verification. Existing account MFA settings were not changed or independently confirmed.
