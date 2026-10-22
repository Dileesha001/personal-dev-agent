"""Live T16 acceptance check; save identities/counts/hashes, never repository text."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from .auth import GitHubError
from .reader import RepositoryReader, file_path, PREFIX
from .vault import CredentialVault


def verify(credential, *, api=None):
    with RepositoryReader(credential, api=api) as reader:
        metadata = reader.metadata()["data"]
        branches = reader.branches()["data"]
        issues = reader.issues()["data"]
        pulls = reader.pull_requests()["data"]
        report = {"scope": reader.verification, "metadata_verified": True,
                  "branch_count": len(branches), "issue_count": len(issues), "pull_request_count": len(pulls),
                  "file_read": None, "issue_context_verified": False, "pr_context_verified": False}
        if branches:
            branch = next((b for b in branches if b["name"] == metadata.get("default_branch")), branches[0])
            tree = reader._get(PREFIX + "/git/trees/" + branch["sha"])
            if not isinstance(tree, dict) or tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
                raise GitHubError("github_incomplete_tree")
            for entry in tree["tree"]:
                if (not isinstance(entry, dict) or entry.get("type") != "blob"
                        or entry.get("mode") not in {"100644", "100755"}
                        or type(entry.get("size")) is not int or not 0 <= entry["size"] <= 16384):
                    continue
                try:
                    file_path(entry.get("path"))
                except GitHubError:
                    continue
                data = reader.read_file(entry["path"], branch["sha"])["data"]
                report["file_read"] = {k: data[k] for k in ("path", "revision", "blob_sha", "sha256")}
                break
        if issues:
            reader.issue(issues[0]["number"])
            report["issue_context_verified"] = True
        if pulls:
            reader.pull_request(pulls[0]["number"])
            report["pr_context_verified"] = True
    report.update(verified_at=datetime.now(timezone.utc).isoformat(), all_session_tokens_revoked=True,
                  repository_content_writes=False, publication="not_published")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = verify(CredentialVault(args.workspace).load())
        raw = json.dumps(report, indent=2) + "\n"
        args.report.write_text(raw, encoding="utf-8")
        print(raw, end="")
    except GitHubError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
