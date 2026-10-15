# Credential handling

Development secrets belong in the owner's password manager, in separate entries for Telegram and any future model provider. These are intended locations, not a claim that values have already been stored. Keep GitHub recovery codes and AWS recovery information there too. No real token is needed for the offline mock.

Retrieve secrets privately for the process when an integration is implemented. Do not put them in command arguments, shell history, screenshots, logs, this worksheet or Git. `.env.example` contains names only; actual `.env` files are ignored. The scaffold does not automatically load dotenv files.

Before cloud deployment, transfer required values from the password manager into AWS Secrets Manager in the confirmed agent account and region. Store secret identifiers in setup metadata, never values. Use a runtime role scoped to the required secret ARNs. Secrets Manager can incur costs; provisioning is deferred under the zero-cost policy.

## Temporary local AWS access

Use the existing named browser-based login profile rather than embedding access keys:

```powershell
aws login --profile personal-dev-agent
aws sts get-caller-identity --profile personal-dev-agent --no-cli-pager
```

Confirm the account before each operation. Today this profile targets the existing Flask account; its name does not create an isolated account. When the agent account is ready, configure a separate profile rather than silently switching the existing target. If IAM Identity Center is later configured, use its named profile and `aws sso login --profile <profile>`.

Temporary credential caches remain outside the repository and must never be copied into it. Do not create long-lived IAM access keys for this project. Administrative credentials are for human setup; the agent must not inherit them or receive unrestricted shell access.
