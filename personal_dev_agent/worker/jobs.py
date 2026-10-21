"""Local owner controls for saved development jobs; no implicit execution."""
import argparse
import json

from personal_dev_agent.config import load_settings, ConfigurationError
from .journal import JournalError
from .recovery import DurableDevelopmentService


def main():
    parser = argparse.ArgumentParser(description="Inspect, cancel or recover local development jobs")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true")
    action.add_argument("--report", metavar="JOB_ID")
    action.add_argument("--cancel", metavar="JOB_ID")
    action.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    try:
        service = DurableDevelopmentService(load_settings())
        if args.list:
            result = service.journal.list()
        elif args.report:
            result = service.get(args.report).report
        elif args.cancel:
            result = service.cancel(args.cancel).report
        else:
            result = service.recover()
    except (ConfigurationError, JournalError) as error:
        parser.exit(1, f"Development job error: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
