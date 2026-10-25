"""Local owner usage controls. No HTTP routes or environment activation flag."""
import argparse
import json
from pathlib import Path

from .limits import UsageLedger


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("status", "disable"))
    parser.add_argument("--state", type=Path, default=Path("data/live-usage.sqlite3"))
    args = parser.parse_args()
    ledger = UsageLedger(args.state)
    if args.operation == "disable":
        ledger.disable()
    print(json.dumps(ledger.report(), indent=2))


if __name__ == "__main__":
    main()
