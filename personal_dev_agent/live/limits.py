"""Transactional local usage admission. Quotas are not an AWS spending cap."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import time
import uuid

from personal_dev_agent.adapters.models.bedrock import (
    ACCOUNT_ID, MODEL_ID, REGION, bounded_json, encode_request,
)
from personal_dev_agent.adapters.models.contract import ModelResponse, ProviderError

SHUTDOWN = datetime(2027, 4, 13, 20, 43, 30, tzinfo=timezone.utc).timestamp()


class LimitError(ValueError):
    """Fixed application control code; never includes supplied content."""


@dataclass(frozen=True)
class LiveLimits:
    output_tokens: int = 1024
    job_tokens: int = 32768
    daily_tokens: int = 100000
    concurrent_jobs: int = 1
    iterations: int = 6
    tool_calls: int = 10
    job_seconds: int = 300
    daily_microusd: int = 20000

    def __post_init__(self):
        for name, low, high in (("output_tokens", 1, 8192), ("job_tokens", 1, 100000),
                ("daily_tokens", 1, 1000000), ("concurrent_jobs", 1, 4),
                ("iterations", 1, 50), ("tool_calls", 1, 100), ("job_seconds", 1, 900),
                ("daily_microusd", 1, 100000)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise LimitError("invalid_limits")
        if not self.output_tokens <= self.job_tokens <= self.daily_tokens:
            raise LimitError("invalid_limits")


def payload_digest(payload):
    return hashlib.sha256(bounded_json(payload, "invalid_request").encode()).hexdigest()


def reserve_tokens(payload):
    # Deliberately conservative local admission units, not an exact tokenizer.
    # Includes UTF-8 JSON bytes and an allowance for provider chat/tool framing.
    return len(bounded_json(payload, "invalid_request").encode()) + 4096


def cost_microusd(input_tokens, output_tokens):
    # Sydney Qwen 30B standard rates: USD .1545 / .6180 per million tokens.
    return (input_tokens * 1545 + output_tokens * 6180 + 9999) // 10000


def funding_check(snapshot, now):
    """Validate a fresh owner-observed funding/access attestation, default deny."""
    try:
        expiry = min(float(snapshot["expires_at"]), SHUTDOWN)
        valid = (snapshot["account_id"] == ACCOUNT_ID and snapshot["region"] == REGION
                 and snapshot["model_id"] == MODEL_ID and snapshot["plan"] == "FREE"
                 and snapshot["status"] == "ACTIVE" and snapshot["model_available"] is True
                 and snapshot["credit_coverage_confirmed"] is True
                 and type(snapshot["remaining_usd"]) in {int, float}
                 and math.isfinite(snapshot["remaining_usd"]) and snapshot["remaining_usd"] > 0
                 and math.isfinite(expiry) and math.isfinite(float(snapshot["observed_at"]))
                 and 0 <= now - float(snapshot["observed_at"]) <= 900 and now < expiry)
    except (KeyError, TypeError, ValueError, OverflowError):
        valid = False
    if not valid:
        raise LimitError("funding_unavailable")


class UsageLedger:
    """One SQLite database for all controlled local jobs; no automatic replay.

    A crashed job retains its concurrency slot and unresolved reservation. Owner
    recovery must confirm process termination; time alone never frees a slot.
    """
    def __init__(self, path, *, clock=time.time):
        self.path = Path(path).resolve()
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS control (
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                    generation INTEGER NOT NULL, limits_json TEXT NOT NULL, funding_json TEXT);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL,
                    generation INTEGER NOT NULL, started REAL NOT NULL, deadline REAL NOT NULL,
                    state TEXT NOT NULL, tools INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS calls (
                    id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                    digest TEXT NOT NULL, day TEXT NOT NULL, state TEXT NOT NULL,
                    charged_tokens INTEGER NOT NULL, charged_microusd INTEGER NOT NULL,
                    input_tokens INTEGER, output_tokens INTEGER, usage_source TEXT NOT NULL,
                    error_code TEXT);
            ''')
            db.execute("INSERT OR IGNORE INTO control VALUES (1,0,0,?,NULL)",
                       (json.dumps(asdict(LiveLimits())),))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if db.in_transaction:
                db.commit()
        except BaseException:
            if db.in_transaction:
                db.rollback()
            raise
        finally:
            db.close()

    def _policy(self, db, job_id=None):
        control = db.execute("SELECT * FROM control WHERE id=1").fetchone()
        if not control["enabled"]:
            raise LimitError("live_disabled")
        now = self.clock()
        funding_check(json.loads(control["funding_json"]), now)
        limits = LiveLimits(**json.loads(control["limits_json"]))
        if job_id is not None:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if (job is None or job["state"] != "running"
                    or job["generation"] != control["generation"]):
                raise LimitError("job_inactive")
            if now < job["started"] or now >= job["deadline"]:
                raise LimitError("job_expired")
        return control, limits

    def authorize(self, funding, limits=None):
        limits = LiveLimits() if limits is None else limits
        if type(limits) is not LiveLimits:
            raise LimitError("invalid_limits")
        funding_check(funding, self.clock())
        if limits.daily_microusd > int(funding["remaining_usd"] * 1000000):
            raise LimitError("funding_unavailable")
        with self._db() as db:
            if db.execute("SELECT 1 FROM jobs WHERE state='running'").fetchone():
                raise LimitError("jobs_active")
            db.execute("UPDATE control SET enabled=1,generation=generation+1,limits_json=?,funding_json=?",
                       (json.dumps(asdict(limits)), json.dumps(funding, allow_nan=False)))

    def disable(self):
        with self._db() as db:
            db.execute("UPDATE control SET enabled=0,generation=generation+1")

    def check(self, job_id):
        with self._db() as db:
            return self._policy(db, job_id)[1]

    def start_job(self, request_key):
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise LimitError("invalid_request_key")
        with self._db() as db:
            control, limits = self._policy(db)
            if db.execute("SELECT 1 FROM jobs WHERE request_key=?", (request_key,)).fetchone():
                raise LimitError("request_already_started")
            if db.execute("SELECT COUNT(*) FROM jobs WHERE state='running'").fetchone()[0] >= limits.concurrent_jobs:
                raise LimitError("concurrency_limit")
            now, job_id = self.clock(), uuid.uuid4().hex
            db.execute("INSERT INTO jobs(id,request_key,generation,started,deadline,state) VALUES(?,?,?,?,?,'running')",
                       (job_id, request_key, control["generation"], now, now + limits.job_seconds))
            return job_id

    def finish_job(self, job_id):
        with self._db() as db:
            if db.execute("SELECT 1 FROM calls WHERE job_id=? AND state IN ('reserved','dispatched')", (job_id,)).fetchone():
                raise LimitError("call_unresolved")
            db.execute("UPDATE jobs SET state='closed' WHERE id=?", (job_id,))

    def reserve(self, job_id, request):
        payload = encode_request(request)
        inputs = reserve_tokens(payload)
        tokens = inputs + request.max_output_tokens
        cost = cost_microusd(inputs, request.max_output_tokens)
        now = self.clock()
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        with self._db() as db:
            _, limits = self._policy(db, job_id)
            if request.max_output_tokens > limits.output_tokens:
                raise LimitError("output_limit")
            rows = db.execute("SELECT * FROM calls WHERE job_id=?", (job_id,)).fetchall()
            if any(row["state"] in {"reserved", "dispatched"} for row in rows):
                raise LimitError("call_unresolved")
            if len(rows) >= limits.iterations:
                raise LimitError("iteration_limit")
            if sum(row["charged_tokens"] for row in rows) + tokens > limits.job_tokens:
                raise LimitError("job_token_limit")
            daily = db.execute("SELECT COALESCE(SUM(charged_tokens),0), COALESCE(SUM(charged_microusd),0) FROM calls WHERE day=?",
                               (day,)).fetchone()
            if daily[0] + tokens > limits.daily_tokens:
                raise LimitError("daily_token_limit")
            # Also cap the entire authorization window across UTC midnight.
            window_cost = db.execute("SELECT COALESCE(SUM(c.charged_microusd),0) FROM calls c JOIN jobs j ON c.job_id=j.id WHERE j.generation=(SELECT generation FROM control WHERE id=1)").fetchone()[0]
            if max(daily[1], window_cost) + cost > limits.daily_microusd:
                raise LimitError("cost_limit")
            call_id = uuid.uuid4().hex
            db.execute("INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (call_id, job_id, payload_digest(payload), day, "reserved", tokens,
                        cost, None, None, "unknown", None,))
            return call_id

    def dispatch(self, job_id, call_id, payload):
        with self._db() as db:
            self._policy(db, job_id)
            row = db.execute("SELECT * FROM calls WHERE id=? AND job_id=?", (call_id, job_id)).fetchone()
            if row is None or row["state"] != "reserved" or row["digest"] != payload_digest(payload):
                raise LimitError("dispatch_denied")
            db.execute("UPDATE calls SET state='dispatched' WHERE id=?", (call_id,))

    def settle(self, call_id, response=None, error_code=None):
        with self._db() as db:
            row = db.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
            if row is None or row["state"] not in {"reserved", "dispatched"}:
                raise LimitError("call_already_settled")
            usage = None if response is None else response.usage
            if usage is not None and usage.source == "reported":
                tokens = usage.total_tokens
                cost = cost_microusd(usage.input_tokens, usage.output_tokens)
                db.execute("UPDATE calls SET state='settled',charged_tokens=?,charged_microusd=?,input_tokens=?,output_tokens=?,usage_source='reported',error_code=? WHERE id=?",
                           (tokens, cost, usage.input_tokens, usage.output_tokens, error_code, call_id))
                if tokens > row["charged_tokens"] or cost > row["charged_microusd"]:
                    # Preserve actual usage and immediately close further admission.
                    db.execute("UPDATE control SET enabled=0,generation=generation+1")
            else:
                # Timeouts/errors/missing usage may still have incurred a bill.
                db.execute("UPDATE calls SET state='uncertain',error_code=? WHERE id=?", (error_code, call_id))

    def record_tools(self, job_id, count):
        if type(count) is not int or count < 0:
            raise LimitError("invalid_tool_count")
        with self._db() as db:
            _, limits = self._policy(db, job_id)
            used = db.execute("SELECT tools FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
            if used + count > limits.tool_calls:
                raise LimitError("tool_limit")
            calls = db.execute("SELECT COUNT(*) FROM calls WHERE job_id=?", (job_id,)).fetchone()[0]
            if calls >= limits.iterations:
                raise LimitError("iteration_limit")
            db.execute("UPDATE jobs SET tools=tools+? WHERE id=?", (count, job_id))

    def report(self):
        with self._db() as db:
            control = dict(db.execute("SELECT * FROM control WHERE id=1").fetchone())
            return {"enabled": bool(control["enabled"]), "generation": control["generation"],
                    "limits": json.loads(control["limits_json"]),
                    "jobs": [dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY started")],
                    "calls": [dict(r) for r in db.execute("SELECT * FROM calls ORDER BY rowid")]}

    def health(self):
        """Bounded operational counters; never export request keys or funding data."""
        with self._db() as db:
            control = db.execute("SELECT * FROM control WHERE id=1").fetchone()
            reason = "ready"
            try:
                self._policy(db)
            except LimitError as error:
                reason = str(error)
            jobs = {row["state"]: row["n"] for row in db.execute(
                "SELECT state,COUNT(*) AS n FROM jobs GROUP BY state")}
            usage = db.execute("SELECT COUNT(*) AS calls,"
                "COALESCE(SUM(charged_tokens),0) AS reserved_or_measured_tokens,"
                "COALESCE(SUM(charged_microusd),0) AS reserved_or_measured_microusd,"
                "COUNT(error_code) AS failures FROM calls").fetchone()
            return {"ready": reason == "ready", "reason": reason,
                    "enabled": bool(control["enabled"]), "jobs_by_state": jobs,
                    "usage": dict(usage), "shutdown_at": SHUTDOWN,
                    "aws_spending_cap": False}


class JobStop:
    def __init__(self, ledger, job_id, cancel=None):
        self.ledger, self.job_id, self.cancel = ledger, job_id, cancel

    def is_set(self):
        if self.cancel is not None and self.cancel.is_set():
            return True
        try:
            self.ledger.check(self.job_id)
            return False
        except (LimitError, sqlite3.Error, OSError):
            return True


class Permit:
    def __init__(self, ledger, job_id, call_id):
        self.ledger, self.job_id, self.call_id = ledger, job_id, call_id

    def dispatch(self, payload):
        self.ledger.dispatch(self.job_id, self.call_id, payload)


class LimitedModel:
    """Reserve before every provider call and settle afterwards, including errors."""
    def __init__(self, ledger, job_id, *, model=None, cancel=None):
        self.ledger, self.job_id, self.model = ledger, job_id, model
        self.stop = JobStop(ledger, job_id, cancel)

    def respond(self, request):
        if self.stop.is_set():
            raise LimitError("live_disabled")
        call_id = self.ledger.reserve(self.job_id, request)
        try:
            if self.stop.is_set():
                raise LimitError("live_disabled")
            if self.model is None:
                from personal_dev_agent.adapters.models import BedrockModel
                from personal_dev_agent.adapters.models.bedrock_transport import BedrockTransport
                model = BedrockModel(BedrockTransport(enabled=True, cancel=self.stop,
                                                     admission=Permit(self.ledger, self.job_id, call_id)))
            else:
                # Offline tests use a trusted fake; still consume its exact permit.
                Permit(self.ledger, self.job_id, call_id).dispatch(encode_request(request))
                model = self.model
            response = model.respond(request)
            if not isinstance(response, ModelResponse) or response.mode != "live":
                raise ProviderError("invalid_response")
        except Exception as error:
            self.ledger.settle(call_id, error_code=error.code if isinstance(error, ProviderError) else "unavailable")
            raise
        self.ledger.settle(call_id, response)
        if self.stop.is_set():
            raise LimitError("live_disabled")
        if response.usage.source != "reported":
            raise LimitError("usage_unknown")
        return response
