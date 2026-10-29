"""Owner-operated review/approval; no browser/model mutation tool is installed."""
from decimal import Decimal, InvalidOperation
import json
import time

from personal_dev_agent.adapters.models.bedrock_transport import _invoke
from personal_dev_agent.adapters.models.contract import ProviderError
from personal_dev_agent.live.limits import SHUTDOWN
from .plan_store import PlanStore
from .plans import POLICY, PlanError, cost_review, retention_plan, safe, template_plan


def funding_guard(funding, cost):
    cost_review({k: v for k, v in cost.items() if k != "status"}, fresh=True)
    try:
        credits = Decimal(funding["credits_usd"])
        if (not credits.is_finite() or credits <= Decimal(cost["monthly_usd"])
                or not 0 <= time.time() - funding["observed"] < 60
                or time.time() >= min(funding["expires"], SHUTDOWN)):
            raise ValueError
    except (ValueError, KeyError, TypeError, InvalidOperation):
        raise PlanError("infra_current_free_funding_required") from None


class InfrastructureService:
    def __init__(self, settings, *, owner_id="local-owner"):
        self.settings, self.owner_id = settings, owner_id
        self.store = PlanStore(settings, owner_id)

    def prepare_retention(self, request_id, target, before, days, cost):
        return self.store.put(request_id, retention_plan(target, before, days, cost))

    def prepare_template(self, request_id, target, before, after):
        return self.store.put(request_id, template_plan(target, before, after))

    def apply(self, plan_id, expected_digest, *, live=False, profile=None, cancel=None):
        if live is not True:
            raise PlanError("infra_live_disabled")
        if cancel is not None and cancel.is_set():
            raise PlanError("infra_cancelled")
        return _request(("apply", self.settings, self.owner_id, plan_id, expected_digest, profile), cancel)

    def _apply(self, plan_id, expected_digest, profile=None, *, session_factory=None):
        from .infrastructure_sdk import RetentionSession
        # Serialize all mutations in this journal, including different approved
        # plans for the same target. The plan lock also guards exact-plan callers.
        with self.store.run_lock("0" * 32) as controller, self.store.run_lock(plan_id) as acquired:
            if not controller or not acquired:
                raise PlanError("infra_already_running")
            record = self.store.get(plan_id)
            if record["digest"] != expected_digest:
                raise PlanError("infra_current_exact_approval_required")
            if record["state"] == "completed":
                return record
            plan = self.store.guard(plan_id, expected_digest)
            if plan["kind"] != "retention_increase" or plan["policy"] != POLICY:
                raise PlanError("infra_operation_not_implemented")
            # Reconstruct the implemented action rather than trusting a stored arbitrary payload.
            reconstructed = retention_plan(plan["scope"], plan["before"], plan["after"]["retention_days"],
                                           {k: v for k, v in plan["cost"].items() if k != "status"})
            if any(plan.get(k) != value for k, value in reconstructed.items()):
                raise PlanError("infra_plan_binding_invalid")
            cost_review({k: v for k, v in plan["cost"].items() if k != "status"}, fresh=True)
            if time.time() >= SHUTDOWN:
                raise PlanError("infra_shutdown_deadline")
            with (session_factory or RetentionSession)(plan["scope"], profile).open() as api:
                def recheck():
                    try:
                        current = api.snapshot()
                    except PlanError as error:
                        if str(error) in {"infra_resource_ownership_changed", "infra_invalid_snapshot"}:
                            self.store.invalidate(plan_id, expected_digest)
                        raise
                    if current != plan["before"]:
                        self.store.invalidate(plan_id, expected_digest)
                        raise PlanError("infra_external_state_changed")

                recheck()
                funding = api.funding()
                funding_guard(funding, plan["cost"])
                # Bind resource ownership/current retention immediately before the durable intent.
                recheck()
                self.store.claim(plan_id, expected_digest)

                def guard():
                    self.store.guard(plan_id, expected_digest, "uncertain")
                    funding_guard(funding, plan["cost"])

                receipt = api.increase(plan, guard)
                self.store.receipt(plan_id, receipt)
                if api.snapshot() != plan["after"]:
                    raise PlanError("infra_write_outcome_uncertain")
                self.store.receipt(plan_id, {**receipt, "verified_after": plan["after"]}, complete=True)
                return self.store.get(plan_id)


def capture(target, *, live=False, profile=None, cancel=None):
    from .plans import validate_scope
    validate_scope(target)
    if live is not True:
        raise PlanError("infra_live_disabled")
    return _request(("capture", target, profile), cancel)


def _worker(connection, payload, timeout):
    try:
        try:
            if payload[0] == "apply":
                _, settings, owner, plan_id, expected, profile = payload
                value = InfrastructureService(settings, owner_id=owner)._apply(plan_id, expected, profile)
            elif payload[0] == "capture":
                from .infrastructure_sdk import RetentionSession
                with RetentionSession(payload[1], payload[2]).open() as api:
                    value = api.snapshot()
            else:
                raise PlanError("infra_operation_not_implemented")
            safe(value)
            result = {"ok": True, "value": value}
        except PlanError as error:
            result = {"ok": False, "error": str(error)}
        except Exception:
            result = {"ok": False, "error": "infra_dispatch_failed_check_journal"}
        raw = json.dumps({"result": result}, allow_nan=False).encode()
        if len(raw) > 262144:
            raw = b'{"result":{"ok":false,"error":"infra_result_too_large_check_journal"}}'
        connection.send_bytes(raw)
    except (OSError, EOFError):
        pass
    finally:
        connection.close()


def _request(payload, cancel):
    if cancel is not None and cancel.is_set():
        raise PlanError("infra_cancelled")
    try:
        result = _invoke(payload, 20, cancel, worker=_worker)
    except ProviderError:
        raise PlanError("infra_dispatch_stopped_check_journal") from None
    if result["ok"] is not True:
        raise PlanError(result["error"])
    return result["value"]
