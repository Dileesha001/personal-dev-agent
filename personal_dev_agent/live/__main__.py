"""Local owner usage controls. No HTTP routes or environment activation flag."""
import argparse
import json
from pathlib import Path

from .limits import UsageLedger
from .audit import emit_event


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("status", "disable", "health"))
    parser.add_argument("--state", type=Path, default=Path("data/live-usage.sqlite3"))
    args = parser.parse_args()
    ledger = UsageLedger(args.state)
    if args.operation == "disable":
        ledger.disable()
        emit_event("emergency_disable", {"enabled": ledger.health()["enabled"]})
    print(json.dumps(ledger.health() if args.operation == "health" else ledger.report(), indent=2))


if __name__ == "__main__":
    main()
