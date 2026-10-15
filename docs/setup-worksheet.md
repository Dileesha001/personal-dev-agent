# Non-secret setup worksheet

Updated: 15 October 2026. Unknowns are pending, not inferred.

| Field | Value | Status / scope |
| --- | --- | --- |
| Owner | Dileesha Ravishan | User supplied |
| Agent project alias | personal-dev-agent | Separate from existing Flask project |
| GitHub owner | Dileesha001 | User supplied |
| Agent repository | Dileesha001/personal-dev-agent | Proposed private repository; remote creation pending authentication |
| Practice repository | Dileesha001/personal-dev-agent-sandbox | User supplied; private visibility not independently verified |
| Practice pull request | https://github.com/Dileesha001/personal-dev-agent-sandbox/pull/1 | Merge status not verified |
| Existing AWS account ID | 802823597623 | Verified previously through STS; existing Flask account |
| Existing AWS project | Greenfield Adventures | Existing project; not agent deployment target |
| Existing workload region | ap-southeast-2 (Sydney) | Verified from existing resources |
| Local CLI profile | personal-dev-agent | Temporary browser-based AWS login; currently points to existing account |
| Human setup role | AccountFullAccessRole | Verified assumed role; administrative setup only |
| Agent runtime role | Pending | Least-privilege role to be designed; do not reuse setup administrator |
| Separate AWS agent project/account | Pending | Must be selected/created before agent deployment |
| Agent deployment region | Pending | Do not infer from the CLI billing region or Flask region |
| Agent deployment name | Pending | No hosted deployment exists |
| Telegram bot username | Pending | User reports account security setup complete; bot identity not supplied |
| Active model provider | mock | Local, no external model requests |
| Optional future provider | OpenAI | Deferred; no paid billing authorized |
| Model API project | Pending | No funded API access verified |
| Spending target | Zero out of pocket | Existing AWS resources still consume free credits |
| GitHub MFA / AWS MFA / Telegram two-step | User reports complete | Not independently inspected |
| Budget email verification | Unresolved | Earlier notification-contact permission denial |
| Local workspace | C:\Users\User\Documents\Codex\personal-dev-agent | Created separately |
| Verified Python environment | C:\Users\User\Documents\Codex\personal-dev-agent\.venv | Python 3.14.7; pip previously verified |
| Docker engine check | Pending | WSL/VirtualMachinePlatform startup previously unresolved |

Account IDs, role names, repository names and bot usernames are identifiers, not credentials. This document belongs in the private repository. Never put tokens, passwords, private keys, MFA seeds, recovery codes, session credentials or secret values here.
