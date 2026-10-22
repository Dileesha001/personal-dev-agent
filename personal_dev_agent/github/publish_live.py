"""Owner OS account CLI; no browser endpoint or model dispatch."""
import argparse
import json
from pathlib import Path

from personal_dev_agent.config import Settings
from personal_dev_agent.worker.journal import JournalError
from .auth import GitHubError, REPOSITORY
from .publication_live import PublicationService, PublicationSession
from .reader import RepositoryReader
from .vault import CredentialVault


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("prepare", "review", "renew", "approve", "reject", "revoke", "execute"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--state-path", type=Path)
    parser.add_argument("--job")
    parser.add_argument("--publication")
    parser.add_argument("--digest")
    parser.add_argument("--base-branch")
    parser.add_argument("--head-branch")
    parser.add_argument("--title")
    parser.add_argument("--body-file", type=Path)
    parser.add_argument("--message")
    parser.add_argument("--write-profile", action="store_true", help="Prepare reads after the owner has enabled the write App profile")
    args = parser.parse_args()
    try:
        settings = Settings(workspace=args.workspace, state_path=args.state_path,
                            repositories=frozenset({REPOSITORY}))
        service = PublicationService(settings)
        if args.operation == "prepare":
            if args.body_file is None or args.body_file.stat().st_size > 16384:
                parser.error("prepare requires a bounded --body-file")
            credential = CredentialVault(settings.workspace).load()
            with (PublicationSession if args.write_profile else RepositoryReader)(credential) as reader:
                result = service.prepare(args.job, reader, base_branch=args.base_branch,
                    head_branch=args.head_branch, title=args.title,
                    body=args.body_file.read_text(encoding="utf-8"), message=args.message)
        elif args.operation == "review":
            result = service.review(args.publication)
        elif args.operation == "renew":
            result = service.renew(args.publication)
        elif args.operation in {"approve", "reject", "revoke"}:
            result = service.decide(args.publication,
                {"approve": "approved", "reject": "rejected", "revoke": "revoked"}[args.operation], args.digest)
        else:
            result = service.execute(args.publication, CredentialVault(settings.workspace).load())
        print(json.dumps(result, indent=2))
    except (GitHubError, JournalError) as error:
        parser.exit(1, str(error) + "\n")
    except (OSError, UnicodeError):
        parser.exit(1, "github_publication_local_file_unavailable\n")


if __name__ == "__main__":
    main()
