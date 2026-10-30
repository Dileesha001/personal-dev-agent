"""Shared fail-closed hosted admission; this is not an AWS spending cap."""
import math
import time
from decimal import Decimal

from .limits import SHUTDOWN


CONTROL_KEY = {"pk": "control#runtime", "sk": "admission"}


def valid_generation(value):
    try:
        return (isinstance(value, (int, Decimal)) and not isinstance(value, bool)
            and math.isfinite(float(value)) and value >= 1 and value == int(value))
    except (ValueError, TypeError, OverflowError):
        return False


def admitted(table, *, clock=time.time):
    try:
        now = clock()
        if type(now) not in (int, float) or not math.isfinite(now) or now >= SHUTDOWN:
            return False
        item = table.get_item(Key=CONTROL_KEY, ConsistentRead=True).get("Item", {})
        observed = float(item["funding_observed_at"])
        raw_expiry = float(item["funding_valid_until"])
        expiry = min(raw_expiry, SHUTDOWN)
        generation = item["generation"]
        return (item["enabled"] is True and item["account_id"] == "145305170734"
            and valid_generation(generation)
            and math.isfinite(observed) and math.isfinite(raw_expiry)
            and 0 <= now - observed <= 900 and now < expiry)
    except Exception:
        # Any unavailable/corrupt control observation denies new execution.
        return False
