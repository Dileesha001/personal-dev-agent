"""Stop only explicitly configured, ownership-verified hosted controllers.

This control never deletes data or resources. Repeated calls are safe; a failed
ownership check prevents all mutations. Worker resource teardown is separate.
"""
from datetime import datetime, timezone
import re
import math

from .limits import SHUTDOWN


class ShutdownError(ValueError):
    pass


def shutdown(functions, client, *, stack_id, now=None, deadline, emergency=False):
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    if (type(now) not in (int, float) or type(deadline) not in (int, float)
            or not math.isfinite(now) or not math.isfinite(deadline)
            or type(emergency) is not bool):
        raise ShutdownError("invalid_shutdown_deadline")
    deadline = min(deadline, SHUTDOWN)
    if not emergency and now < deadline:
        raise ShutdownError("shutdown_not_due")
    if (not isinstance(stack_id, str) or not re.fullmatch(
            r"arn:aws:cloudformation:ap-southeast-2:145305170734:stack/[A-Za-z0-9-]+/[A-Za-z0-9-]+", stack_id)
            or not isinstance(functions, (tuple, list)) or not 1 <= len(functions) <= 4
            or len(set(functions)) != len(functions)):
        raise ShutdownError("invalid_shutdown_scope")
    verified = []
    for arn in functions:
        if not isinstance(arn, str) or not re.fullmatch(
                r"arn:aws:lambda:ap-southeast-2:145305170734:function:[A-Za-z0-9_-]+", arn):
            raise ShutdownError("invalid_shutdown_scope")
        tags = client.list_tags(Resource=arn).get("Tags", {})
        if tags.get("AgentStackId") != stack_id:
            raise ShutdownError("shutdown_ownership_mismatch")
        verified.append(arn)
    receipts = []
    for arn in verified:
        client.put_function_concurrency(FunctionName=arn, ReservedConcurrentExecutions=0)
        observed = client.get_function_concurrency(FunctionName=arn)
        if observed.get("ReservedConcurrentExecutions") != 0:
            raise ShutdownError("shutdown_unconfirmed")
        receipts.append({"function": arn, "reserved_concurrency": 0})
    return {"status": "admission_disabled", "receipts": receipts,
            "active_executions_terminated": False, "resources_deleted": False}
