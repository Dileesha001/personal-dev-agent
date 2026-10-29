"""Bounded host SDK reads using frozen credentials and fixed service endpoints."""
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import json
import math
import re

from personal_dev_agent.adapters.models.bedrock_transport import _bound_client, _invoke
from personal_dev_agent.adapters.models.contract import ProviderError
from .reads import ACCOUNT, BILLING_REGION, REGION, AwsReadError, validate

MAX_PAGES = 2
MAX_ITEMS = 30


def _text(value, maximum=128):
    if not isinstance(value, str) or not value or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise AwsReadError("invalid_response")
    return value


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise AwsReadError("invalid_response")
    return value


def _identity(scope, identity):
    if (not isinstance(identity, dict) or identity.get("Account") != ACCOUNT
            or not isinstance(identity.get("Arn"), str)
            or not re.fullmatch(r"arn:aws:sts::145305170734:assumed-role/" + re.escape(scope.role_name)
                                + r"/[A-Za-z0-9_+=,.@-]{2,64}", identity["Arn"])):
        raise AwsReadError("authentication")


def _sdk_read(scope, operation, arguments, profile=None):
    validate(scope, operation, arguments)
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError, ConnectTimeoutError, ReadTimeoutError

    try:
        session = boto3.Session(profile_name=profile, region_name=REGION)
        credentials = session.get_credentials()
        if credentials is None:
            raise AwsReadError("authentication")
        frozen = credentials.get_frozen_credentials()
        if not frozen.token:
            raise AwsReadError("authentication")
        auth = {"aws_access_key_id": frozen.access_key, "aws_secret_access_key": frozen.secret_key,
                "aws_session_token": frozen.token}
        with ExitStack() as cleanup:
            clients = {}

            def client(service, region):
                key = (service, region)
                if key not in clients:
                    config = Config(region_name=region, connect_timeout=2, read_timeout=4,
                        retries={"total_max_attempts": 1, "mode": "standard"},
                        ignore_configured_endpoint_urls=True, signature_version="v4")
                    clients[key] = cleanup.enter_context(closing(session.client(service, config=config,
                        endpoint_url=f"https://{service}.{region}.amazonaws.com", **auth)))
                    _bound_client(clients[key])
                return clients[key]

            sts = client("sts", REGION)

            def check():
                _identity(scope, sts.get_caller_identity())

            check()
            receipt = {"ok": True, "mode": "live_read", "account": ACCOUNT, "region": REGION,
                       "role": scope.role_name, "operation": operation,
                       "observed_at": datetime.now(timezone.utc).isoformat(), "untrusted_data": True}
            if operation == "aws_identity":
                return receipt
            if operation == "aws_stack_inventory":
                cf = client("cloudformation", REGION)
                pages = iter(cf.get_paginator("list_stack_resources").paginate(StackName=arguments["stack"]))
                items, truncated = [], False
                for _ in range(MAX_PAGES):
                    check()
                    try:
                        page = next(pages)
                    except StopIteration:
                        break
                    rows = page.get("StackResourceSummaries")
                    if not isinstance(rows, list):
                        raise AwsReadError("invalid_response")
                    available = MAX_ITEMS - len(items)
                    for row in rows[:available]:
                        items.append({"logical_id": _text(row.get("LogicalResourceId")),
                            "type": _text(row.get("ResourceType")), "status": _text(row.get("ResourceStatus"))})
                    truncated = bool(page.get("NextToken")) or len(rows) > available
                    if len(items) >= MAX_ITEMS or not page.get("NextToken"):
                        break
                receipt.update(stack=arguments["stack"], resources=items, truncated=truncated)
                return receipt
            # Free Tier is an explicitly named global billing endpoint exception.
            ft = client("freetier", BILLING_REGION)
            check()
            plan = ft.get_account_plan_state()
            if plan.get("accountId") != ACCOUNT:
                raise AwsReadError("authentication")
            plan_type, status = plan.get("accountPlanType"), plan.get("accountPlanStatus")
            if plan_type not in {"FREE", "PAID"} or status not in {"NOT_STARTED", "ACTIVE", "EXPIRED"}:
                raise AwsReadError("invalid_response")
            credits = plan.get("accountPlanRemainingCredits")
            remaining = None if credits is None else {"amount": _number(credits.get("amount")),
                                                       "unit": _text(credits.get("unit"), 8)}
            expiry = plan.get("accountPlanExpirationDate")
            if expiry is not None and (not isinstance(expiry, datetime) or expiry.tzinfo is None):
                raise AwsReadError("invalid_response")
            pages = iter(ft.get_paginator("get_free_tier_usage").paginate(
                filter={"Dimensions": {"Key": "REGION", "Values": [REGION], "MatchOptions": ["EQUALS"]}},
                PaginationConfig={"PageSize": 15}))
            items, truncated = [], False
            for _ in range(MAX_PAGES):
                check()
                try:
                    page = next(pages)
                except StopIteration:
                    break
                rows = page.get("freeTierUsages")
                if not isinstance(rows, list):
                    raise AwsReadError("invalid_response")
                available = MAX_ITEMS - len(items)
                for row in rows[:available]:
                    if row.get("region") != REGION:
                        raise AwsReadError("invalid_response")
                    items.append({"service": _text(row.get("service")), "region": REGION,
                        "actual_usage": _number(row.get("actualUsageAmount")),
                        "offer_limit": _number(row.get("limit")), "unit": _text(row.get("unit"), 64)})
                truncated = bool(page.get("nextToken")) or len(rows) > available
                if len(items) >= MAX_ITEMS or not page.get("nextToken"):
                    break
            receipt.update(billing_region=BILLING_REGION, plan_type=plan_type, plan_status=status,
                remaining_credits=remaining, expires_at=None if expiry is None else expiry.isoformat(),
                offer_usage=items, truncated=truncated, actual_bill_available=False,
                limitation="Funding and limited Free Tier offer usage only; missing usage is not zero spend or proof of coverage.")
            return receipt
    except AwsReadError:
        raise
    except ProviderError:
        raise AwsReadError("invalid_response") from None
    except (ConnectTimeoutError, ReadTimeoutError):
        raise AwsReadError("timeout") from None
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        safe = {"AccessDenied": "authentication", "AccessDeniedException": "authentication",
                "ExpiredToken": "authentication", "ExpiredTokenException": "authentication",
                "Throttling": "rate_limit", "ThrottlingException": "rate_limit",
                "ValidationError": "not_found"}
        raise AwsReadError(safe.get(code, "unavailable")) from None
    except BotoCoreError:
        raise AwsReadError("authentication") from None
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        raise AwsReadError("invalid_response") from None


def _worker(connection, payload, timeout):
    try:
        try:
            result = _sdk_read(*payload)
        except AwsReadError as error:
            result = {"ok": False, "error": str(error)}
        except Exception:
            result = {"ok": False, "error": "aws_unavailable"}
        encoded = json.dumps({"result": result}, allow_nan=False).encode()
        if len(encoded) > 16384:
            encoded = b'{"result":{"ok":false,"error":"aws_invalid_response"}}'
        connection.send_bytes(encoded)
    except (OSError, EOFError):
        pass  # Parent cancellation may close the pipe before this read finishes.
    finally:
        connection.close()


def request(scope, operation, arguments, profile, cancel):
    validate(scope, operation, arguments)
    try:
        return _invoke((scope, operation, arguments, profile), 20, cancel, worker=_worker)
    except ProviderError as error:
        raise AwsReadError("cancelled" if cancel is not None and cancel.is_set() else error.code) from None
