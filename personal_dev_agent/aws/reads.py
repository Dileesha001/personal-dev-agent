"""Fixed AWS read tools; account, region and credentials are never model arguments."""
from dataclasses import dataclass
import json
import re

from personal_dev_agent.adapters.models import ToolDefinition
from personal_dev_agent.live.jobs import LiveTool
from personal_dev_agent.state.redaction import SecretRedactor

ACCOUNT = "145305170734"
REGION = "ap-southeast-2"
BILLING_REGION = "us-east-1"
OPERATIONS = ("aws_identity", "aws_stack_inventory", "aws_cost_status")


class AwsReadError(ValueError):
    def __init__(self, code):
        allowed = {"disabled", "invalid_scope", "invalid_arguments", "authentication", "timeout",
                   "rate_limit", "unavailable", "invalid_response", "not_found", "cancelled"}
        self.code = code if code in allowed else "unavailable"
        super().__init__("aws_" + self.code)


@dataclass(frozen=True)
class ReadScope:
    role_arn: str
    stacks: tuple[str, ...] = ()
    account: str = ACCOUNT
    region: str = REGION

    def __post_init__(self):
        if (self.account != ACCOUNT or self.region != REGION or not isinstance(self.role_arn, str)
                or not re.fullmatch(r"arn:aws:iam::145305170734:role/personal-dev-agent/[A-Za-z][A-Za-z0-9-]{0,54}-aws-read", self.role_arn)
                or not isinstance(self.stacks, tuple) or len(self.stacks) > 5
                or any(not isinstance(s, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,127}", s) for s in self.stacks)
                or len(set(self.stacks)) != len(self.stacks)):
            raise AwsReadError("invalid_scope")

    @property
    def role_name(self):
        return self.role_arn.rsplit("/", 1)[-1]


def validate(scope, name, arguments):
    if type(scope) is not ReadScope:
        raise AwsReadError("invalid_scope")
    if name not in OPERATIONS or not isinstance(arguments, dict):
        raise AwsReadError("invalid_arguments")
    if name == "aws_stack_inventory":
        if set(arguments) != {"stack"} or arguments["stack"] not in scope.stacks:
            raise AwsReadError("invalid_arguments")
    elif arguments:
        raise AwsReadError("invalid_arguments")


class AwsReadConnector:
    def __init__(self, scope, *, enabled=False, profile=None, transport=None, cancel=None):
        if type(scope) is not ReadScope or (profile is not None and (
                not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile)
                or profile == "personal-dev-agent-setup")):
            raise AwsReadError("invalid_scope")
        if type(enabled) is not bool:
            raise AwsReadError("invalid_scope")
        self.scope, self.enabled, self.profile = scope, enabled, profile
        self.transport, self.cancel = transport, cancel

    def execute(self, name, arguments):
        validate(self.scope, name, arguments)
        if not self.enabled:
            raise AwsReadError("disabled")
        if self.cancel is not None and self.cancel.is_set():
            raise AwsReadError("cancelled")
        from .transport import request
        result = (request if self.transport is None else self.transport)(
            self.scope, name, dict(arguments), self.profile, self.cancel)
        try:
            encoded = json.dumps(result, allow_nan=False)
            if (not isinstance(result, dict) or type(result.get("ok")) is not bool
                    or len(encoded.encode()) > 16384 or SecretRedactor().clean(encoded) != encoded):
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            raise AwsReadError("invalid_response") from None
        return result

    def tools(self):
        bindings = []
        for name in OPERATIONS:
            if name == "aws_stack_inventory" and not self.scope.stacks:
                continue
            schema = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
            if name == "aws_stack_inventory":
                schema.update(properties={"stack": {"type": "string", "enum": list(self.scope.stacks)}}, required=["stack"])
            description = {
                "aws_identity": "Verify the selected agent AWS read role and account.",
                "aws_stack_inventory": "Read bounded resource metadata for one owner-selected Sydney stack; no secrets or outputs.",
                "aws_cost_status": "Read agent-account Free Tier credit/plan status and Sydney offer usage; not a bill or spending cap.",
            }[name]
            bindings.append(LiveTool(ToolDefinition(name, description, json.dumps(schema)),
                lambda arguments, operation=name: validate(self.scope, operation, arguments),
                lambda arguments, operation=name: self.execute(operation, arguments)))
        return tuple(bindings)
