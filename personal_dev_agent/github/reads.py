"""Owner-operated read-only GitHub CLI and explicit connector."""
import argparse
import json
from pathlib import Path

from .auth import GitHubError, REPOSITORY
from .reader import RepositoryReader, file_path, sha
from .vault import CredentialVault

OPERATIONS = {"inspect_repository": "metadata", "list_branches": "branches",
              "list_issues": "issues", "list_pull_requests": "pull_requests",
              "read_file": "read_file", "read_issue": "issue", "read_pull_request": "pull_request"}


class GitHubReadConnector:
    """Trusted explicit interface; the offline model loop keeps FakeConnector."""
    def __init__(self, credential, *, api=None):
        self.credential, self.api = credential, api

    def execute(self, name, arguments):
        extra = {"read_file": {"path", "revision"}, "read_issue": {"number"},
                 "read_pull_request": {"number"}}.get(name, set())
        if (name not in OPERATIONS or not isinstance(arguments, dict)
                or set(arguments) != {"repository"} | extra or arguments["repository"] != REPOSITORY):
            raise GitHubError("github_invalid_read_operation")
        if name == "read_file":
            file_path(arguments["path"])
            sha(arguments["revision"])
        elif name in {"read_issue", "read_pull_request"}:
            RepositoryReader._number(arguments["number"])
        with RepositoryReader(self.credential, repository=arguments["repository"], api=self.api) as reader:
            return getattr(reader, OPERATIONS[name])(**{key: arguments[key] for key in extra})


def main():
    parser = argparse.ArgumentParser(description="Explicit read-only access to the selected private sandbox")
    parser.add_argument("operation", choices=OPERATIONS)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--path")
    parser.add_argument("--revision", help="Exact 40-character commit SHA; resolve using list_branches")
    parser.add_argument("--number", type=int)
    args = parser.parse_args()
    arguments = {"repository": args.repository}
    for key in ("path", "revision", "number"):
        value = getattr(args, key)
        if value is not None:
            arguments[key] = value
    try:
        connector = GitHubReadConnector(CredentialVault(args.workspace).load())
        print(json.dumps(connector.execute(args.operation, arguments), indent=2))
    except GitHubError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
