# Credential handling

T29 defines [setup/runtime/worker separation and rotation/revocation procedures](runtime-permissions.md),
with local process credential filtering and reviewed IaC roles. No cloud roles
or secrets were provisioned by that work.

Development secrets belong in the owner's password manager, in separate entries for GitHub and any approved model provider. These are intended locations, not a claim that values have already been stored. Keep GitHub recovery codes and AWS recovery information there too. No real token is needed for the offline mock.

Retrieve secrets privately for the process when an integration is implemented. Do not put them in command arguments, shell history, screenshots, logs, this worksheet or Git. `.env.example` contains names only; actual `.env` files are ignored. The scaffold does not automatically load dotenv files.

T15's [local GitHub App setup](github-authentication.md) stores its RSA key directly in an approved Windows current-user DPAPI vault outside the repository, with a protected user-only directory ACL. It does not use or copy the human `gh` login token. No plaintext key file or token is exported. Unused OAuth/webhook secrets are discarded; short-lived verification tokens remain in memory and are revoked. The App's installation passed sandbox-only scope checks on 21 October 2026. Recovery codes and other human account secrets remain in the owner's password manager; never paste them into chat.

Before cloud deployment, transfer required values from the password manager into AWS Secrets Manager in the confirmed agent account and region. Store secret identifiers in setup metadata, never values. Use a runtime role scoped to the required secret ARNs. Secrets Manager can incur costs; provisioning is deferred under the zero-cost policy.

## Temporary local AWS access

Use a dedicated named browser-based login profile rather than embedding access keys. Browser login for the following human setup profile completed on 21 October 2026; temporary sessions may expire:

```powershell
aws login --profile personal-dev-agent-setup
aws sts get-caller-identity --profile personal-dev-agent-setup --region ap-southeast-2 --no-cli-pager
```

Require account `145305170734` before account-specific reads or actions; STS verified this account through `personal-dev-agent-setup` on 21 October 2026. The historical `personal-dev-agent` profile previously targeted the existing Flask account; do not reuse or silently switch it. The setup profile was created by the authorized browser login and may be unavailable inside the restricted execution environment. If IAM Identity Center is later configured, use its named profile and `aws sso login --profile <profile>`.

Temporary credential caches remain outside the repository and must never be copied into it. Do not create long-lived IAM access keys for this project. Administrative credentials are for human setup; the agent must not inherit them or receive unrestricted shell access.
