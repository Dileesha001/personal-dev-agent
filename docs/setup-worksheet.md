# Non-secret setup worksheet

Updated: 21 October 2026. Local baseline and separate agent AWS account identity/plan were verified; see [the hosting assessment](hosting-feasibility.md). Other details retain their stated verification status. Unknowns are pending, not inferred.

| Field | Value | Status / scope |
| --- | --- | --- |
| Owner | Dileesha Ravishan | User supplied |
| Agent project alias | personal-dev-agent | Separate from existing Flask project |
| GitHub owner | Dileesha001 | User supplied |
| Agent repository | Dileesha001/personal-dev-agent | Created private and pushed through the human CLI login on 21 October 2026; excluded from the agent App |
| Practice repository | Dileesha001/personal-dev-agent-sandbox | Verified private on 21 October 2026; immutable repository ID 1418471514; owner ID 181053167 |
| Agent GitHub App | thea-the-agent / App ID 5407309 | Verified 21 October 2026: installation 173658251, selected sandbox only, metadata read-only; encrypted local backend vault; see github-authentication.md |
| Practice pull request | https://github.com/Dileesha001/personal-dev-agent-sandbox/pull/1 | Merge status not verified |
| Existing AWS account ID | 802823597623 | Verified previously through STS; existing Flask account |
| Existing AWS project | Greenfield Adventures | Existing project; not agent deployment target |
| Existing workload region | ap-southeast-2 (Sydney) | Verified from existing resources |
| Historical CLI profile | personal-dev-agent | Previously targeted the existing account; no profiles returned by the current session's CLI on 21 October 2026 |
| Human setup role | AccountFullAccessRole | Verified in agent account through dedicated setup profile; administrative setup only |
| Agent runtime role | Pending | Least-privilege role to be designed; do not reuse setup administrator |
| Separate AWS agent project/account | 145305170734 | Verified through STS on 21 October 2026 |
| Agent setup profile | personal-dev-agent-setup | Browser login completed; specify profile and region explicitly; not a runtime identity |
| Agent account plan / credits | FREE, ACTIVE / USD 200.00 | Verified after all five credit activities on 21 October 2026; see [activity evidence](credit-activities.md); recheck before use |
| Agent deployment region | ap-southeast-2 (Sydney) | Owner selected; service/model availability and regional pricing verification pending |
| Agent plan expiry | 2027-04-20T20:43:30.642000+00:00 | Verified with Free Tier API; individual credit-grant restrictions still require predeployment checks |
| Disable / teardown deadline | 2027-04-13T20:43:30.642000+00:00 | Seven-day margin calculated; automation not yet implemented |
| Agent deployment name | Pending | No hosted deployment exists |
| Active model provider | mock | Local, no external model requests |
| Future live adapter | ResponsesModel placeholder | T06 exposes the shared provider contract and keeps live transport explicitly disabled; T20 integration pending |
| Model API project | Pending | No funded API access verified |
| Spending target | Zero out of pocket | Existing AWS resources still consume free credits |
| GitHub MFA / AWS MFA | User reports complete | Not independently inspected |
| Budget email verification | Unresolved | Earlier notification-contact permission denial |
| Local workspace | E:\personal-dev-agent | Verified current working directory on 21 October 2026 |
| Verified Python environment | E:\personal-dev-agent\.venv | Python 3.14.7, 64-bit; executable and prefix verified on 21 October 2026 |
| Docker engine check | Verified locally | Docker Desktop Linux/WSL2 isolation and recovery checks passed; see isolated-worker.md and pre-github-audit.md |

Account IDs, role names and repository names are identifiers, not credentials. This document belongs in the private repository. Never put tokens, passwords, private keys, MFA seeds, recovery codes, session credentials or secret values here.

## Local baseline verification

Run from `E:\personal-dev-agent` on 21 October 2026:

```powershell
.\.venv\Scripts\python.exe -c "import sys; print(sys.executable); print(sys.prefix); print(sys.version)"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Verified executable: `E:\personal-dev-agent\.venv\Scripts\python.exe`; prefix: `E:\personal-dev-agent\.venv`; Python version: `3.14.7`. All **6 tests passed** (2 boundary tests and 4 local web tests). Tests used the offline mock and loopback HTTP server; no live provider or external integration was tested.
