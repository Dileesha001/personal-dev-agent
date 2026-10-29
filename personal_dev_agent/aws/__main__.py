"""Explicit owner CLI; never loads setup credentials or enables browser tools."""
import argparse
import json

from .reads import AwsReadConnector, AwsReadError, OPERATIONS, ReadScope


def main():
    parser = argparse.ArgumentParser(description="Scoped read-only agent-account AWS tools")
    parser.add_argument("operation", choices=OPERATIONS)
    parser.add_argument("--role-arn", required=True, help="Exact dedicated read-role ARN, from reviewed deployment output")
    parser.add_argument("--allowed-stack", action="append", default=[])
    parser.add_argument("--stack")
    parser.add_argument("--profile", help="Scoped temporary-role profile, never the setup profile")
    parser.add_argument("--live", action="store_true", help="Explicitly enable these fixed reads")
    args = parser.parse_args()
    try:
        scope = ReadScope(args.role_arn, tuple(args.allowed_stack))
        connector = AwsReadConnector(scope, enabled=args.live, profile=args.profile)
        result = connector.execute(args.operation, {} if args.stack is None else {"stack": args.stack})
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    except AwsReadError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
