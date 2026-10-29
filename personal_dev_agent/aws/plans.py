"""Local infrastructure review and a single supported retention-increase proposal."""
import hashlib
import json
import re
import time

from personal_dev_agent.state.redaction import SecretRedactor
from .reads import ACCOUNT, REGION

POLICY = "aws-infrastructure-v1"
RETENTION_DAYS = (1, 3, 5, 7, 14, 30, 60, 90)


class PlanError(ValueError):
    """Only fixed codes are exposed by the controller."""


def canonical(value):
    try:
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        if len(raw.encode()) > 524288:
            raise ValueError
        return raw
    except (ValueError, TypeError, RecursionError):
        raise PlanError("infra_invalid_document") from None


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def safe(value):
    raw = canonical(value)
    # Compare normalized forms: the redactor deliberately uses different JSON whitespace.
    if json.loads(SecretRedactor().clean(raw)) != value:
        raise PlanError("infra_sensitive_document")
    return value


def scope(stack, role_arn):
    if (not isinstance(stack, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,50}", stack)
            or role_arn != f"arn:aws:iam::{ACCOUNT}:role/personal-dev-agent/{stack}-infra-review"):
        raise PlanError("infra_invalid_scope")
    return {"account": ACCOUNT, "region": REGION, "stack": stack, "role_arn": role_arn,
            "log_group": f"/personal-dev-agent/{stack}/api"}


def validate_scope(value):
    if not isinstance(value, dict) or value != scope(value.get("stack"), value.get("role_arn")):
        raise PlanError("infra_invalid_scope")


def snapshot(value, target):
    validate_scope(target)
    if (not isinstance(value, dict) or set(value) != {"scope", "stack_id", "creation_time", "retention_days"}
            or value["scope"] != target
            or not isinstance(value["stack_id"], str)
            or not re.fullmatch(r"arn:aws:cloudformation:ap-southeast-2:145305170734:stack/"
                               + re.escape(target["stack"]) + r"/[A-Za-z0-9-]{1,128}", value["stack_id"])
            or type(value["creation_time"]) is not int or value["creation_time"] <= 0
            or type(value["retention_days"]) is not int or value["retention_days"] not in RETENTION_DAYS):
        raise PlanError("infra_invalid_snapshot")
    return value


def cost_review(value, *, fresh=False):
    if (not isinstance(value, dict) or set(value) != {"monthly_usd", "assumptions", "pricing_source", "verified_at", "logs_eligible"}
            or not isinstance(value["monthly_usd"], str)
            or not re.fullmatch(r"(?:0|[1-9][0-9]?)\.[0-9]{2}", value["monthly_usd"])
            or not isinstance(value["assumptions"], str) or not 10 <= len(value["assumptions"]) <= 2000
            or value["pricing_source"] != "https://aws.amazon.com/cloudwatch/pricing/"
            or type(value["verified_at"]) not in (int, float) or not 0 < value["verified_at"] <= time.time() + 5
            or value["logs_eligible"] is not True):
        raise PlanError("infra_cost_review_required")
    safe(value)
    if fresh and not 0 <= time.time() - value["verified_at"] < 900:
        raise PlanError("infra_cost_review_expired")
    return value


def retention_plan(target, before, days, cost):
    snapshot(before, target)
    cost_review(cost)
    if type(days) is not int or days not in RETENTION_DAYS or days <= before["retention_days"]:
        raise PlanError("infra_only_bounded_retention_increases_supported")
    return safe({"kind": "retention_increase", "policy": POLICY, "scope": target,
        "before": before, "after": {**before, "retention_days": days},
        "action": {"name": "logs:PutRetentionPolicy", "parameters": {
            "logGroupName": target["log_group"], "retentionInDays": days}},
        "resource_diff": [{"logical_id": "ApiLogs", "type": "AWS::Logs::LogGroup",
                           "property": "RetentionInDays", "before": before["retention_days"], "after": days}],
        "permission_changes": [], "required_permissions": ["sts:GetCallerIdentity", "cloudformation:DescribeStackResource",
            "logs:DescribeLogGroups", "logs:PutRetentionPolicy", "freetier:GetAccountPlanState"],
        "cost": {"status": "owner_attested", **cost},
        "rollback": ["No automatic rollback. Restoring shorter retention may expire retained logs.",
                     "A decrease is unsupported and requires a separately implemented, reviewed operation.",
                     "Update the reviewed IaC definition separately; this operation can introduce CloudFormation drift."],
        "limitations": ["Retention can increase storage cost; the estimate is not an AWS spending cap.",
                        "Final checks cannot eliminate the remote read/write race.",
                        "Only logs:PutRetentionPolicy is implemented; no create, delete, deployment or shell operation."]})


def _template(value):
    if (not isinstance(value, dict) or not isinstance(value.get("Resources"), dict)
            or len(value["Resources"]) > 100 or len(canonical(value).encode()) > 200000):
        raise PlanError("infra_invalid_template")
    safe(value)
    def check(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if (str(key).lower() in {"password", "secretstring", "secretaccesskey", "privatekey", "apikey", "clientsecret"}
                        and not (isinstance(child, str) and child.startswith("{{resolve:") and child.endswith("}}"))):
                    raise PlanError("infra_sensitive_document")
                if item.get("NoEcho") is True and "Default" in item:
                    raise PlanError("infra_sensitive_document")
                check(child)
        elif isinstance(item, list):
            for child in item:
                check(child)
    check(value)
    return value


def template_plan(target, before, after):
    validate_scope(target)
    _template(before)
    _template(after)
    changes, permissions = [], []
    for name in sorted(set(before["Resources"]) | set(after["Resources"])):
        old, new = before["Resources"].get(name), after["Resources"].get(name)
        if old == new:
            continue
        change = {"logical_id": name, "change": "add" if old is None else "remove" if new is None else "modify",
                  "before": old, "after": new, "replacement": "unverified; requires AWS change-set review"}
        changes.append(change)
        kinds = [item.get("Type", "") for item in (old, new) if isinstance(item, dict)]
        if any(kind.startswith("AWS::IAM::") or kind.endswith("Policy") or kind == "AWS::KMS::Key" for kind in kinds):
            permissions.append(change)
    sections = [{"section": name, "before": before.get(name), "after": after.get(name)}
                for name in sorted(set(before) | set(after)) if name != "Resources" and before.get(name) != after.get(name)]
    return safe({"kind": "template_review", "policy": POLICY, "scope": target,
        "before_digest": digest(before), "after_digest": digest(after), "resource_diff": changes,
        "permission_changes": permissions, "section_changes": sections,
        "cost": {"status": "unverified", "monthly_usd": None,
                 "implications": "Requote every changed service, data retention, transfer and teardown retention before deployment."},
        "rollback": ["Preserve the exact baseline artifact bound by before_digest.",
                     "AWS replacement/deletion effects are unverified; data restoration is not guaranteed.",
                     "Review rollback, retained data and backups per resource before creating an AWS change set."],
        "limitations": ["Local structural diff only; intrinsic functions, conditions and replacement rules are not evaluated.",
                        "This is not a live AWS change set and cannot be executed by this controller."]})
