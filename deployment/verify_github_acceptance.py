"""Owner-operated T35 live PR reconciliation and disposable-token revocation."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from personal_dev_agent.config import Settings
from personal_dev_agent.github.auth import GitHubError, REPOSITORY
from personal_dev_agent.github.publication_live import PublicationService, PublicationSession
from personal_dev_agent.github.reader import PREFIX
from personal_dev_agent.github.vault import CredentialVault


def verify(workspace, proposal):
    service = PublicationService(Settings(workspace=workspace,
        repositories=frozenset({REPOSITORY})))
    review = service.review(proposal["id"])
    if review["digest"] != proposal["digest"] or review["decision"] != "approved":
        raise GitHubError("acceptance_approved_plan_mismatch")
    with PublicationSession(CredentialVault(Path.cwd()).load()) as reader:
        results = {step: service._reconcile(reader, review["plan"], step)
            for step in ("tree", "commit", "branch", "pull_request")}
        token = reader._token
        api = reader.api
    # The context revoked this disposable installation token. Verify the remote
    # denial, never revoke the App key or alter the owner's installation.
    try:
        api.request("GET", PREFIX, token)
    except GitHubError as error:
        if str(error) != "github_http_401":
            raise
        denial = str(error)
    else:
        raise GitHubError("acceptance_revoked_token_still_accepted")
    finally:
        token = None
    if service.review(proposal["id"])["steps"] != review["steps"]:
        raise GitHubError("acceptance_journal_changed")
    return dict(task="T35", mode="LIVE", verified_at=datetime.now(timezone.utc).isoformat(),
        repository=REPOSITORY, results=results, token_revoked=True,
        revoked_token_remote_denial=denial, journal_unchanged=True,
        repository_writes=False, all_passed=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--proposal", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = verify(args.workspace, json.loads(args.proposal.read_text(encoding="utf-8")))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
