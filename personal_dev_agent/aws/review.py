"""Owner OS session is the authorization boundary; no HTTP/model apply endpoint."""
import argparse
import json
from pathlib import Path

from personal_dev_agent.config import Settings, ConfigurationError
from personal_dev_agent.worker.journal import JournalError
from .infrastructure import InfrastructureService, capture
from .plans import PlanError, scope


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PlanError("infra_duplicate_json_key")
        result[key] = value
    return result


def load(path):
    if path is None:
        raise PlanError("infra_input_file_required")
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(200001)
        if len(raw) > 200000:
            raise PlanError("infra_input_too_large")
        return json.loads(raw, object_pairs_hook=_pairs)
    except (OSError, ValueError, UnicodeError):
        raise PlanError("infra_invalid_input_file") from None


def main():
    parser = argparse.ArgumentParser(description="Review exact AWS infrastructure plans; one retention-increase operation")
    parser.add_argument("operation", choices=("template-plan", "retention-plan", "show", "approve", "reject", "revoke", "capture", "apply"))
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--stack")
    parser.add_argument("--role-arn")
    parser.add_argument("--request-id")
    parser.add_argument("--plan-id")
    parser.add_argument("--digest")
    parser.add_argument("--before")
    parser.add_argument("--after")
    parser.add_argument("--snapshot")
    parser.add_argument("--cost-review")
    parser.add_argument("--days", type=int)
    parser.add_argument("--profile")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    try:
        if args.operation == "capture":
            value = capture(scope(args.stack, args.role_arn), live=args.live, profile=args.profile)
        else:
            service = InfrastructureService(Settings(workspace=args.workspace.resolve()))
            if args.operation == "template-plan":
                value = service.prepare_template(args.request_id, scope(args.stack, args.role_arn), load(args.before), load(args.after))
            elif args.operation == "retention-plan":
                value = service.prepare_retention(args.request_id, scope(args.stack, args.role_arn), load(args.snapshot), args.days, load(args.cost_review))
            elif args.operation == "show":
                value = service.store.get(args.plan_id)
            elif args.operation in {"approve", "reject", "revoke"}:
                decision = {"approve": "approved", "reject": "rejected", "revoke": "revoked"}[args.operation]
                value = service.store.decide(args.plan_id, args.digest, decision)
            else:
                value = service.apply(args.plan_id, args.digest, live=args.live, profile=args.profile)
        print(json.dumps({"ok": True, "value": value}, indent=2))
        return 0
    except PlanError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1
    except (JournalError, ConfigurationError):
        print(json.dumps({"ok": False, "error": "infra_local_configuration_or_storage_unavailable"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
