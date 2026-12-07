"""CLI entry point for JARVIS local Dev Copilot."""
import argparse
import json
import sys

from personal_dev_agent.config import ConfigurationError, load_settings
from personal_dev_agent.copilot import (
    CopilotError, CopilotPublicationBridge, DevCopilot, handle_dev_command, select_local_worker,
)
from personal_dev_agent.github.publication_plan import PublicationError
from personal_dev_agent.worker.development import DevelopmentError
from personal_dev_agent.worker.journal import JournalError


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS local Dev Copilot")
    parser.add_argument("--worker", default="host", help="Local worker mode: host or docker (ec2 blocked)")
    parser.add_argument("--docker-image", help="Pinned sha256:... image ID when --worker docker")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--inspect", action="store_true", help="Inspect workspace Git state and tracked files")
    action.add_argument("--run-tests", action="store_true", help="Run unittest suite in isolated worker")
    action.add_argument("--summarize-diff", nargs="?", const="", metavar="JOB_ID", help="Summarize saved job diff")
    action.add_argument("--command", metavar="TEXT", help="Execute a text or voice dev command")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
        worker = select_local_worker(args.worker, image_id=args.docker_image)
        copilot = DevCopilot(settings, worker=worker)
        bridge = CopilotPublicationBridge(settings)
        if args.inspect:
            res = copilot.inspect_repository()
            print(json.dumps({k: v for k, v in res.items() if k != "files"}, indent=2))
            return 0
        if args.run_tests:
            res = copilot.run_tests()
            print(res["summary_text"])
            return 0 if res["ok"] else 1
        if args.summarize_diff is not None:
            res = copilot.review_diff(args.summarize_diff or None)
            print(res["summary_text"])
            return 0
        out = handle_dev_command(args.command, copilot, publication_bridge=bridge)
        if out is None:
            print("Not a recognized dev copilot command.")
            return 1
        print(out["text"])
        return 0
    except (ConfigurationError, CopilotError, DevelopmentError, JournalError, PublicationError, ValueError) as error:
        print(f"Copilot error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
