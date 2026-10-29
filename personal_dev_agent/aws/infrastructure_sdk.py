"""Only ownership/funding reads and scoped PutRetentionPolicy; no generic AWS executor."""
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from decimal import Decimal
import re
import time

from personal_dev_agent.adapters.models.bedrock_transport import _bound_client
from personal_dev_agent.adapters.models.contract import ProviderError
from personal_dev_agent.live.limits import SHUTDOWN
from .plans import PlanError, snapshot, validate_scope
from .reads import ACCOUNT, REGION


class RetentionSession:
    def __init__(self, target, profile=None):
        validate_scope(target)
        if profile is not None and (not isinstance(profile, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile)
                                    or profile == "personal-dev-agent-setup"):
            raise PlanError("infra_scoped_profile_required")
        self.target, self.profile = target, profile

    @contextmanager
    def open(self):
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError, ConnectTimeoutError, ReadTimeoutError
        try:
            session = boto3.Session(profile_name=self.profile, region_name=REGION)
            credentials = session.get_credentials()
            if credentials is None:
                raise PlanError("infra_authentication")
            frozen = credentials.get_frozen_credentials()
            if not frozen.token:
                raise PlanError("infra_authentication")
            auth = {"aws_access_key_id": frozen.access_key, "aws_secret_access_key": frozen.secret_key,
                    "aws_session_token": frozen.token}
            with ExitStack() as cleanup:
                self.clients = {}
                for name, region in (("sts", REGION), ("cloudformation", REGION), ("logs", REGION), ("freetier", "us-east-1")):
                    config = Config(region_name=region, connect_timeout=2, read_timeout=4,
                                    retries={"total_max_attempts": 1, "mode": "standard"},
                                    ignore_configured_endpoint_urls=True, signature_version="v4")
                    client = cleanup.enter_context(closing(session.client(name, config=config,
                        endpoint_url=f"https://{name}.{region}.amazonaws.com", **auth)))
                    self.clients[name] = _bound_client(client)
                self.check_identity()
                yield self
        except PlanError:
            raise
        except ProviderError:
            raise PlanError("infra_invalid_aws_response") from None
        except (ConnectTimeoutError, ReadTimeoutError):
            raise PlanError("infra_aws_timeout") from None
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            mapped = {"AccessDenied": "authentication", "AccessDeniedException": "authentication",
                      "Throttling": "rate_limit", "ThrottlingException": "rate_limit",
                      "ResourceNotFoundException": "not_found", "ValidationError": "not_found"}
            raise PlanError("infra_aws_" + mapped.get(code, "unavailable")) from None
        except BotoCoreError:
            raise PlanError("infra_authentication") from None
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            raise PlanError("infra_invalid_aws_response") from None

    def check_identity(self):
        value = self.clients["sts"].get_caller_identity()
        role = self.target["role_arn"].rsplit("/", 1)[-1]
        if (value.get("Account") != ACCOUNT or not isinstance(value.get("Arn"), str)
                or not re.fullmatch(f"arn:aws:sts::{ACCOUNT}:assumed-role/" + re.escape(role)
                                    + r"/[A-Za-z0-9_+=,.@-]{2,64}", value["Arn"])):
            raise PlanError("infra_account_or_role_mismatch")

    def snapshot(self):
        self.check_identity()
        detail = self.clients["cloudformation"].describe_stack_resource(
            StackName=self.target["stack"], LogicalResourceId="ApiLogs")["StackResourceDetail"]
        if (detail.get("StackName") != self.target["stack"] or detail.get("LogicalResourceId") != "ApiLogs"
                or detail.get("ResourceType") != "AWS::Logs::LogGroup"
                or detail.get("PhysicalResourceId") != self.target["log_group"]
                or detail.get("ResourceStatus") not in {"CREATE_COMPLETE", "UPDATE_COMPLETE", "IMPORT_COMPLETE"}):
            raise PlanError("infra_resource_ownership_changed")
        self.check_identity()
        result = self.clients["logs"].describe_log_groups(logGroupNamePrefix=self.target["log_group"], limit=50)
        groups = result.get("logGroups", [])
        exact = [g for g in groups if g.get("logGroupName") == self.target["log_group"]]
        arn = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{self.target['log_group']}"
        if len(exact) != 1 or exact[0].get("arn") not in {arn, arn + ":*"}:
            raise PlanError("infra_resource_ownership_changed")
        group = exact[0]
        return snapshot({"scope": self.target, "stack_id": detail["StackId"],
                         "creation_time": group["creationTime"], "retention_days": group.get("retentionInDays")}, self.target)

    def funding(self):
        self.check_identity()
        value = self.clients["freetier"].get_account_plan_state()
        expiry = value.get("accountPlanExpirationDate")
        credits = value.get("accountPlanRemainingCredits", {})
        if (value.get("accountId") != ACCOUNT or value.get("accountPlanType") != "FREE"
                or value.get("accountPlanStatus") != "ACTIVE" or credits.get("unit") != "USD"
                or type(credits.get("amount")) not in (int, float)
                or not isinstance(expiry, datetime) or expiry.tzinfo is None):
            raise PlanError("infra_current_free_funding_required")
        amount = Decimal(str(credits["amount"]))
        if not amount.is_finite() or amount <= 0:
            raise PlanError("infra_current_free_funding_required")
        return {"observed": time.time(), "credits_usd": str(amount), "expires": min(expiry.timestamp(), SHUTDOWN)}

    def increase(self, plan, guard):
        # Never accept an AWS method, arbitrary log group or command from input.
        self.check_identity()
        guard()
        result = self.clients["logs"].put_retention_policy(
            logGroupName=self.target["log_group"], retentionInDays=plan["after"]["retention_days"])
        request_id = result.get("ResponseMetadata", {}).get("RequestId")
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_id):
            raise PlanError("infra_unconfirmed_write_response")
        return {"aws_request_id": request_id, "operation": "logs:PutRetentionPolicy", "acknowledged": True}
