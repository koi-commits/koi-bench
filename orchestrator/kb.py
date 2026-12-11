"""Offline manifest registration and orchestrator state."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4


MANIFEST_FIELDS = (
    "schema_version", "job_id", "request_key", "mode", "input_ref", "policy_ref",
    "recipe_id", "roles", "evaluator_id", "limits", "deadline_at",
)
ROLE_FIELDS = ("builder", "reviewer")
LIMIT_MINIMA = {
    "timeout_seconds": 1,
    "max_attempts_per_stage": 1,
    "max_review_rounds": 0,
    "max_artifact_bytes": 1,
}
ADAPTERS = ("claude", "codex")
RECIPES = ("build-review-verify-v1", "single-v1")
HASH_REF = re.compile(r"sha256:[0-9a-f]{64}")
BYTE_HASH = re.compile(r"[0-9a-f]{64}")
PROMOTION_SLOT = re.compile(r"(?:build|verify|review|fix|promote|final)#(?:0|[1-9][0-9]*)")
DEADLINE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
TIMEOUT = re.compile(r"[1-9][0-9]{0,2}")
CRASHPOINTS = (
    "after_intent_commit", "after_supervisor_launch", "after_running_commit", "after_collect",
    "after_cas_write", "before_promotion_commit", "after_promotion_commit", "after_verification_record",
)


class CrashPoint:
    def __init__(self, value):
        if not isinstance(value, str):
            raise ManifestError("O05: invalid KB_CRASHPOINT")
        match = re.fullmatch(r"(CP[1-8]|[a-z_]+)(?::([1-9][0-9]*))?", value)
        if not match or not (match[1].startswith("CP") or match[1] in CRASHPOINTS):
            raise ManifestError("O05: invalid KB_CRASHPOINT")
        self.target = int(match[1][2:]) if match[1].startswith("CP") else CRASHPOINTS.index(match[1]) + 1
        try:
            self.remaining = int(match[2] or "1")
        except ValueError as exc:
            raise ManifestError("O05: invalid crashpoint occurrence") from exc

    def __call__(self, point):
        if point == self.target:
            self.remaining -= 1
            if self.remaining == 0:
                os._exit(137)


class ManifestError(ValueError):
    """A rejected manifest or submission."""


def strict_loads(raw):
    """Decode UTF-8 JSON without duplicate keys or noninteger numbers."""
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ManifestError(f"M01: duplicate key {key!r}")
            result[key] = value
        return result

    def reject_number(token):
        raise ManifestError(f"M02: disallowed number {token!r}")

    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        if not isinstance(raw, str):
            raise ManifestError("M01: JSON input must be UTF-8 bytes or text")
        return json.loads(raw, object_pairs_hook=object_pairs,
                          parse_float=reject_number, parse_constant=reject_number)
    except ManifestError:
        raise
    except (ValueError, TypeError, RecursionError) as exc:
        raise ManifestError(f"M01: invalid JSON ({exc})") from exc


def canonical_json(value):
    """Encode the §4.7 JSON representation."""
    def check(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ManifestError("M01: JSON object keys must be strings")
                check(child)
        elif isinstance(item, list):
            for child in item:
                check(child)
        elif item is not None and not isinstance(item, (str, int)):
            raise ManifestError("M02: only integer JSON numbers are allowed")

    try:
        check(value)
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except ManifestError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ManifestError(f"M01: cannot encode JSON ({exc})") from exc


def sha256_ref(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def policy_hash(policy):
    """Return the §4.7 hash of an authorization document without approval."""
    return sha256_ref(canonical_json({key: val for key, val in policy.items() if key != "approval"}))


def field_errors(value, fields, rule, label):
    if not isinstance(value, dict):
        return [f"{rule}: {label} must be an object"]
    return (
        [f"{rule}: unknown {label} field {key!r}" for key in value if key not in fields]
        + [f"{rule}: missing {label} field {key!r}" for key in fields if key not in value]
    )


def parse_timestamp(value, field):
    if not isinstance(value, str) or not DEADLINE.fullmatch(value):
        raise ManifestError(f"{field}: expected RFC 3339 with timezone and whole seconds")
    if value.endswith("-00:00"):
        raise ManifestError(f"{field}: unknown local offset -00:00")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ManifestError(f"{field}: invalid date or time") from None


def valid_deadline(value):
    if value is None:
        return True
    try:
        parse_timestamp(value, "deadline_at")
    except ManifestError:
        return False
    return True


def read_environment(env):
    """Parse the timing inputs specified by ADR-003 A1 and A3."""
    config = {}
    for key, default in (("KB_EVAL_TIMEOUT_S", 120), ("KB_HALT_CONFIRM_TIMEOUT_S", 60)):
        value = env.get(key, str(default))
        if not isinstance(value, str) or not TIMEOUT.fullmatch(value) or int(value) > 300:
            raise ManifestError(f"{key}: expected an integer from 1 to 300")
        config[key] = int(value)
    config["KB_NOW"] = parse_timestamp(env["KB_NOW"], "KB_NOW") if "KB_NOW" in env else None
    if "KB_CRASHPOINT" in env:
        config["KB_CRASHPOINT"] = CrashPoint(env["KB_CRASHPOINT"])
    return config


def validate_manifest(obj):
    """Return rule-coded §4.1 errors for any decoded JSON value."""
    errors = field_errors(obj, MANIFEST_FIELDS, "M03", "manifest")
    if errors:
        return errors
    if obj["schema_version"] != "0.1":
        errors.append("M04: schema_version must be '0.1'")
    for key in ("job_id", "request_key", "evaluator_id"):
        if not isinstance(obj[key], str) or not obj[key].strip():
            errors.append(f"M04: {key} must be a nonempty string")
    if obj["mode"] not in ("engineering", "evaluation"):
        errors.append("M04: invalid mode")
    for key in ("input_ref", "policy_ref"):
        if not isinstance(obj[key], str) or not HASH_REF.fullmatch(obj[key]):
            errors.append(f"M05: {key} must be a lowercase SHA-256 reference")
    recipe = obj["recipe_id"]
    if recipe not in RECIPES:
        errors.append("M06: invalid recipe_id")
    roles = obj["roles"]
    role_errors = field_errors(roles, ROLE_FIELDS, "M07", "roles")
    errors.extend(role_errors)
    if not role_errors:
        builder, reviewer = roles["builder"], roles["reviewer"]
        if builder not in ADAPTERS:
            errors.append("M07: invalid builder")
        if recipe == "single-v1" and reviewer is not None:
            errors.append("M07: single-v1 requires a null reviewer")
        if recipe == "build-review-verify-v1" and (reviewer not in ADAPTERS or reviewer == builder):
            errors.append("M07: reviewer must be a different adapter from builder")
    limits = obj["limits"]
    limit_errors = field_errors(limits, LIMIT_MINIMA, "M08", "limits")
    errors.extend(limit_errors)
    if not limit_errors:
        for key, minimum in LIMIT_MINIMA.items():
            if type(limits[key]) is not int or limits[key] < minimum:
                errors.append(f"M08: {key} must be an integer >= {minimum}")
    if not valid_deadline(obj["deadline_at"]):
        errors.append("M09: deadline_at must be null or a valid RFC 3339 timestamp")
    if not errors:
        try:
            canonical_json(obj)
        except ManifestError as exc:
            errors.append(str(exc))
    return errors


def decode_manifest(raw):
    obj = strict_loads(raw)
    errors = validate_manifest(obj)
    if errors:
        raise ManifestError("\n".join(errors))
    return obj


def manifest_name(request_key):
    return hashlib.sha256(request_key.encode("utf-8")).hexdigest() + ".json"


def sync_directory(directory):
    # The deliverable targets Linux. Windows can run the offline logic tests.
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def durable_replace(destination, data):
    stream = NamedTemporaryFile(dir=destination.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, destination)
        sync_directory(destination.parent)
    finally:
        tmp.unlink(missing_ok=True)


JOB_TRANSITIONS = {
    "queued": {"active", "blocked", "cancelled"},
    "active": {"promoted", "failed", "blocked", "quarantined", "cancelled"},
    "blocked": {"active", "cancelled"},
    "promoted": set(),
    "failed": set(),
    "cancelled": set(),
    "quarantined": set(),
}
JOB_REASONS = {
    "blocked": {"auth", "quota_exhausted", "policy_denied", "deadline_guard",
                "unresolved_defect", "reviewer_conflict", "review_limit"},
    "quarantined": {"security_alert", "security_claim", "integrity", "logic_error"},
}
JOB_STATUSES = (JOB_TRANSITIONS.keys() - JOB_REASONS.keys()) | {
    f"{kind}({reason})" for kind, reasons in JOB_REASONS.items() for reason in reasons
}
ATTEMPT_TRANSITIONS = {
    "planned": {"running", "uncertain", "infra_error", "cancelled"},
    "running": {"exited", "uncertain", "infra_error", "cancelled"},
    "exited": {"collected", "uncertain", "infra_error", "cancelled"},
    "collected": set(),
    "uncertain": set(),
    "infra_error": set(),
    "cancelled": set(),
}
ATTEMPT_ROLE = {"build": "builder", "fix": "builder", "review": "reviewer"}
ATTEMPT_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
FAILURE_CATEGORIES = (
    "task_failure", "timeout", "invalid_output", "quota_exhausted", "auth_error",
    "provider_unavailable", "unclassified", "uncertain", "infra_crash",
    "sandbox_violation", "policy_denied", "deadline_guard",
)


class StateError(ValueError):
    """Invalid input to a state operation."""


class CasError(StateError):
    """A rejected artifact or inconsistent CAS object."""


class CasIntegrityError(CasError):
    """A recorded CAS object is missing or its content disagrees."""


INSPECT_FIELDS = (
    "ok", "reasons", "source_sha256", "canonical_hash", "repacked_path", "repacked_sha256",
    "claim_status", "claim", "findings_status", "security_alerts",
)


def is_hash(value, pattern=BYTE_HASH):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def absolute_path(value):
    return isinstance(value, str) and "\0" not in value and Path(value).is_absolute()


def read_inspect(raw):
    """Validate the evaluator's ADR-002 B1 envelope without interpreting Agent claims."""
    try:
        obj = strict_loads(raw)
    except ManifestError as exc:
        raise CasError("invalid inspect JSON") from exc
    if field_errors(obj, INSPECT_FIELDS, "B1", "inspect response"):
        raise CasError("invalid inspect fields")
    if (type(obj["ok"]) is not bool or not isinstance(obj["reasons"], list)
            or any(not isinstance(reason, str) for reason in obj["reasons"])
            or obj["ok"] == bool(obj["reasons"]) or not is_hash(obj["source_sha256"])):
        raise CasError("invalid inspect decision or source hash")
    claim_status = obj["claim_status"]
    if (claim_status not in ("valid", "absent", "malformed")
            or (not isinstance(obj["claim"], dict) if claim_status == "valid" else obj["claim"] is not None)
            or obj["findings_status"] not in ("valid", "absent", "malformed")):
        raise CasError("invalid inspect claim or findings status")
    alerts = obj["security_alerts"]
    if (not isinstance(alerts, list) or (obj["ok"] and alerts)
            or any(not isinstance(alert, dict) or alert.keys() != {"kind", "detail"}
                   or alert["kind"] not in ("canary_hit", "secret_fingerprint_hit", "other")
                   or not isinstance(alert["detail"], str) for alert in alerts)):
        raise CasError("invalid inspect security alerts")
    if obj["ok"]:
        if (not is_hash(obj["canonical_hash"], HASH_REF) or not absolute_path(obj["repacked_path"])
                or not is_hash(obj["repacked_sha256"])):
            raise CasError("invalid inspect repack")
    elif any(obj[key] is not None for key in ("canonical_hash", "repacked_path", "repacked_sha256")):
        raise CasError("rejected inspect response contains a repack")
    return obj


def digest_file(path, output=None):
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
            if output is not None:
                output.write(chunk)
    return digest.hexdigest(), size


CAS_SCHEMA = """
CREATE TABLE IF NOT EXISTS cas_objects (
    artifact_hash TEXT NOT NULL PRIMARY KEY,
    bytes_sha256 TEXT NOT NULL
);
"""


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT NOT NULL PRIMARY KEY,
    request_key TEXT NOT NULL UNIQUE,
    manifest BLOB NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    stage TEXT NOT NULL DEFAULT 'build' CHECK (stage IN ('build','verify','review','fix','promote')),
    round INTEGER NOT NULL DEFAULT 0 CHECK (round >= 0)
);
CREATE TABLE IF NOT EXISTS attempts (
    attempt_id TEXT NOT NULL PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    attempt_no INTEGER NOT NULL CHECK (attempt_no > 0),
    stage TEXT NOT NULL CHECK (stage IN ('build','review','fix')),
    round INTEGER NOT NULL CHECK (round >= 0),
    role TEXT NOT NULL CHECK (role IN ('builder','reviewer')),
    adapter_id TEXT NOT NULL CHECK (adapter_id IN ('claude','codex')),
    status TEXT NOT NULL CHECK (status IN
        ('planned','running','exited','collected','uncertain','infra_error','cancelled')),
    unit_name TEXT,
    workspace_ref TEXT,
    configuration_hash TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    intent_committed_at TEXT NOT NULL,
    service_result TEXT,
    exit_status INTEGER,
    artifact_hash TEXT,
    claim_status TEXT CHECK (claim_status IN ('valid','absent','malformed')),
    claim_ref TEXT,
    stdout_ref TEXT,
    failure_category TEXT,
    UNIQUE (job_id, attempt_no),
    UNIQUE (job_id, attempt_id)
);
CREATE TABLE IF NOT EXISTS verifications (
    schema_version TEXT NOT NULL CHECK (schema_version = '0.1'),
    verification_id TEXT NOT NULL PRIMARY KEY,
    job_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    evaluator_id TEXT NOT NULL,
    evaluator_version TEXT NOT NULL,
    evaluator_hash TEXT NOT NULL,
    sandbox_profile_id TEXT NOT NULL CHECK (sandbox_profile_id IN ('driver','scenario')),
    artifact_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pass','fail','invalid','infra_error','timeout')),
    checks_total INTEGER NOT NULL CHECK (checks_total >= 0),
    checks_passed INTEGER NOT NULL CHECK (checks_passed BETWEEN 0 AND checks_total),
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    evidence_ref TEXT NOT NULL,
    CHECK (checks_total > 0 OR status = 'invalid'),
    CHECK (status <> 'pass' OR checks_passed = checks_total),
    FOREIGN KEY (job_id, attempt_id) REFERENCES attempts(job_id, attempt_id)
);
CREATE TRIGGER IF NOT EXISTS verifications_no_update BEFORE UPDATE ON verifications
BEGIN SELECT RAISE(ABORT, 'verifications are append-only'); END;
CREATE TRIGGER IF NOT EXISTS verifications_no_delete BEFORE DELETE ON verifications
BEGIN SELECT RAISE(ABORT, 'verifications are append-only'); END;
CREATE TRIGGER IF NOT EXISTS verifications_no_replace BEFORE INSERT ON verifications
WHEN EXISTS (SELECT 1 FROM verifications WHERE verification_id = NEW.verification_id)
  OR EXISTS (SELECT 1 FROM verifications WHERE rowid = NEW.rowid)
BEGIN SELECT RAISE(ABORT, 'verifications are append-only'); END;
CREATE TABLE IF NOT EXISTS promotions (
    job_id TEXT NOT NULL,
    slot TEXT NOT NULL,
    artifact_hash TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    PRIMARY KEY (job_id, slot),
    FOREIGN KEY (job_id, attempt_id) REFERENCES attempts(job_id, attempt_id)
);
CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY CHECK (event_id > 0),
    job_id TEXT REFERENCES jobs(job_id),
    kind TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_replace BEFORE INSERT ON events
WHEN EXISTS (SELECT 1 FROM events WHERE event_id = NEW.event_id)
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TABLE IF NOT EXISTS halt_status (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    confirmed INTEGER NOT NULL CHECK (confirmed IN (0, 1))
);
"""


class State:
    """The control domain owns this database and serializes its writers."""

    def __init__(self, root, now=None, crash=None):
        self.root = Path(root)
        self.registrations = self.root / "jobs"
        self.database = self.root / "state.sqlite3"
        self.now = now
        self.crash = crash or (lambda point: None)
        self.registrations.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2):
                raise StateError("unsupported database schema")
            if version < 2:
                with db:
                    db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + CAS_SCHEMA)
                    # Another process may have initialized while this writer waited.
                    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                        self.import_registrations(db)
                        sync_directory(self.root)
                        sync_directory(self.root.parent)
                    db.execute("PRAGMA user_version = 2")

    @contextmanager
    def connection(self, begin=None):
        with closing(sqlite3.connect(self.database, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = EXTRA")
            if begin:
                db.execute(begin)
            yield db

    @staticmethod
    def append_event(db, job_id, kind, **detail):
        db.execute("INSERT INTO events(job_id, kind, detail) VALUES (?, ?, ?)",
                   (job_id, kind, canonical_json(detail).decode("utf-8")))

    @staticmethod
    def insert_job(db, obj, data):
        job_id, request_key = obj["job_id"], obj["request_key"]
        if db.execute("SELECT 1 FROM jobs WHERE job_id = ?", (job_id,)).fetchone():
            raise ManifestError("M12: job_id already has a different request_key")
        db.execute("INSERT INTO jobs(job_id, request_key, manifest) VALUES (?, ?, ?)",
                   (job_id, request_key, data))
        State.append_event(db, job_id, "job_registered")

    def import_registrations(self, db):
        # O01 used one canonical file per request. Import once, before accepting new writes.
        for path in sorted(self.registrations.glob("*.json")):
            data = path.read_bytes()
            obj = decode_manifest(data)
            if path.name != manifest_name(obj["request_key"]) or data != canonical_json(obj):
                raise ManifestError("M13: invalid existing registration")
            self.insert_job(db, obj, data)

    def submit(self, obj):
        data = canonical_json(obj)
        job_id, request_key = obj["job_id"], obj["request_key"]
        with self.connection("BEGIN IMMEDIATE") as db:
            existing = db.execute("SELECT manifest FROM jobs WHERE request_key = ?",
                                  (request_key,)).fetchone()
            if existing is not None:
                if existing["manifest"] != data:
                    raise ManifestError("M10: request_key already has a different manifest")
                return {"job_id": job_id, "deduplicated": True}
            self.insert_job(db, obj, data)
            # A crash here can leave a file without a committed row. Only the database
            # confers registration after the one-time O01 import.
            durable_replace(self.registrations / manifest_name(request_key), data)
        return {"job_id": job_id, "deduplicated": False}

    @staticmethod
    def job(db, job_id):
        if not isinstance(job_id, str):
            raise StateError("invalid job_id")
        row = db.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise StateError("unknown job")
        return row

    def set_job_status(self, job_id, status):
        if not isinstance(status, str) or status not in JOB_STATUSES:
            raise StateError("invalid job status")
        with self.connection("BEGIN IMMEDIATE") as db:
            self._set_job_status(db, self.job(db, job_id), status)

    def _set_job_status(self, db, job, status):
        job_id, previous = job["job_id"], job["status"]
        kind, prev_kind = status.partition("(")[0], previous.partition("(")[0]
        promotions = db.execute("SELECT * FROM promotions WHERE job_id = ?", (job_id,)).fetchall()
        recovery = (status in ("quarantined(integrity)", "quarantined(logic_error)")
                    and promotions and prev_kind not in ("queued", "quarantined"))
        if kind not in JOB_TRANSITIONS[prev_kind] and not recovery:
            raise StateError(f"illegal job transition {previous} -> {status}")
        if kind == "promoted" and (job["stage"] != "promote" or not any(
            row["slot"].startswith("final#") and self._has_pass(db, job, row["attempt_id"], row["artifact_hash"])
            for row in promotions
        )):
            raise StateError("promotion requires a committed final promotion with a bound PASS in the promote stage")
        db.execute("UPDATE jobs SET status = ? WHERE job_id = ?", (status, job_id))
        self.append_event(db, job_id, "job_status_changed", previous=previous, status=status)

    def advance_stage(self, job_id, stage):
        with self.connection("BEGIN IMMEDIATE") as db:
            job = self.job(db, job_id)
            obj = strict_loads(job["manifest"])
            transitions = ({"build": ("verify",), "verify": ("promote",)}
                           if obj["recipe_id"] == "single-v1" else
                           {"build": ("verify",), "verify": ("review",), "review": ("fix", "promote"),
                            "fix": ("verify",)})
            if job["status"] != "active" or stage not in transitions.get(job["stage"], ()):
                raise StateError(f"illegal stage transition {job['stage']} -> {stage}")
            round_no = job["round"] + (stage == "fix")
            if round_no > obj["limits"]["max_review_rounds"]:
                raise StateError("review round limit reached")
            db.execute("UPDATE jobs SET stage = ?, round = ? WHERE job_id = ?", (stage, round_no, job_id))
            self.append_event(db, job_id, "job_stage_changed", stage=stage, round=round_no)

    def plan_attempt(self, job_id, attempt_id, adapter_id, configuration_hash, input_hash):
        if not isinstance(attempt_id, str) or not ATTEMPT_ID.fullmatch(attempt_id):
            raise StateError("invalid attempt_id")
        if adapter_id not in ADAPTERS:
            raise StateError("invalid adapter_id")
        for value in (configuration_hash, input_hash):
            if not isinstance(value, str) or not HASH_REF.fullmatch(value):
                raise StateError("invalid attempt hash")
        with self.connection("BEGIN IMMEDIATE") as db:
            job = self.job(db, job_id)
            role = ATTEMPT_ROLE.get(job["stage"])
            if job["status"] != "active" or role is None:
                raise StateError("job is not in an active attempt stage")
            if db.execute("SELECT 1 FROM attempts WHERE attempt_id = ?", (attempt_id,)).fetchone():
                raise StateError("attempt_id already exists")
            number = db.execute("SELECT COALESCE(MAX(attempt_no), 0) + 1 FROM attempts WHERE job_id = ?",
                                (job_id,)).fetchone()[0]
            now = self.now or datetime.now(timezone.utc)
            db.execute(
                """INSERT INTO attempts(attempt_id, job_id, attempt_no, stage, round, role, adapter_id,
                                        status, configuration_hash, input_hash, intent_committed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?)""",
                (attempt_id, job_id, number, job["stage"], job["round"], role, adapter_id,
                 configuration_hash, input_hash, now.isoformat(timespec="seconds")),
            )
            self.append_event(db, job_id, "attempt_intent_committed", attempt_id=attempt_id)

    def start_attempt(self, job_id, attempt_id, adapter_id, configuration_hash, input_hash, *, prepare, launch):
        """Commit intent, then call prepare and launch, which raise on failure (§5.2)."""
        self.plan_attempt(job_id, attempt_id, adapter_id, configuration_hash, input_hash)
        self.crash(1)
        prepare(attempt_id)
        launch(attempt_id)
        self.crash(2)
        self.advance_attempt(attempt_id, "running")
        self.crash(3)

    @staticmethod
    def _attempt_state(db, attempt_id):
        row = db.execute("SELECT job_id, status, failure_category FROM attempts WHERE attempt_id = ?",
                         (attempt_id,)).fetchone()
        if row is None:
            raise StateError("unknown attempt")
        return row

    def advance_attempt(self, attempt_id, status, *, failure_category=None, claim_status=None,
                        stopped=None, artifact_hash=None):
        if not isinstance(attempt_id, str):
            raise StateError("invalid attempt_id")
        if failure_category is not None and failure_category not in FAILURE_CATEGORIES:
            raise StateError("invalid failure_category")
        if claim_status is not None and (claim_status not in ("valid", "absent", "malformed")
                                         or status != "collected"):
            raise StateError("invalid claim_status")
        with self.connection("BEGIN IMMEDIATE") as db:
            self._advance_attempt(db, attempt_id, self._attempt_state(db, attempt_id), status,
                                  failure_category, claim_status, stopped, artifact_hash)

    def _advance_attempt(self, db, attempt_id, row, status, failure_category, claim_status=None,
                         stopped=None, artifact_hash=None):
        previous = row["status"]
        if not isinstance(status, str) or status not in ATTEMPT_TRANSITIONS[previous]:
            raise StateError(f"illegal attempt transition {previous} -> {status}")
        if failure_category is not None and row["failure_category"] not in (None, failure_category):
            raise StateError("attempt already has a failure category")
        db.execute(
            """UPDATE attempts SET status = ?, failure_category = COALESCE(failure_category, ?),
                                   claim_status = COALESCE(claim_status, ?),
                                   service_result = COALESCE(service_result, ?),
                                   exit_status = COALESCE(exit_status, ?),
                                   artifact_hash = COALESCE(artifact_hash, ?) WHERE attempt_id = ?""",
            (status, failure_category, claim_status, *(stopped or (None, None)), artifact_hash, attempt_id),
        )
        self.append_event(db, row["job_id"], "attempt_status_changed", attempt_id=attempt_id,
                          previous=previous, status=status, failure_category=failure_category)

    def record_attempt_failure(self, attempt_id, failure_category):
        """Record a late failure once without changing the attempt state."""
        if not isinstance(attempt_id, str):
            raise StateError("invalid attempt_id")
        if failure_category not in FAILURE_CATEGORIES:
            raise StateError("invalid failure_category")
        with self.connection("BEGIN IMMEDIATE") as db:
            row = self._attempt_state(db, attempt_id)
            if row["status"] not in ("exited", "collected"):
                raise StateError("attempt must be exited or collected")
            if row["failure_category"] is not None:
                raise StateError("attempt already has a failure category")
            db.execute("UPDATE attempts SET failure_category = ? WHERE attempt_id = ?",
                       (failure_category, attempt_id))
            self.append_event(db, row["job_id"], "attempt_failure_recorded", attempt_id=attempt_id,
                              failure_category=failure_category)

    def cas_path(self, artifact_hash):
        if not is_hash(artifact_hash, HASH_REF):
            raise CasError("invalid canonical artifact hash")
        digest = artifact_hash[7:]
        return self.root / "cas" / "sha256" / digest[:2] / digest

    @staticmethod
    def _cas_directories(path):
        return path.parent, path.parent.parent, path.parent.parent.parent

    def _cas_file_ok(self, path):
        return (not any(p.is_symlink() for p in (path, *self._cas_directories(path)))
                and path.is_file() and not stat.S_IMODE(path.stat().st_mode) & 0o222)

    def _check_cas(self, db, artifact_hash):
        path = self.cas_path(artifact_hash)
        row = db.execute("SELECT bytes_sha256 FROM cas_objects WHERE artifact_hash = ?",
                         (artifact_hash,)).fetchone()
        try:
            if row is None or not self._cas_file_ok(path):
                raise CasIntegrityError("missing or invalid CAS object")
            if digest_file(path)[0] != row["bytes_sha256"]:
                raise CasIntegrityError("CAS byte hash mismatch")
        except FileNotFoundError as exc:
            raise CasIntegrityError("missing CAS object") from exc
        return path, row["bytes_sha256"]

    def store_cas(self, collect, inspect_json):
        """Store only a verified repack. A stored object alone is audit evidence."""
        fields = ("status", "bytes", "sha256", "rejected_count", "artifact_path")
        if (field_errors(collect, fields, "A", "collect response") or collect["status"] != "ok"
                or type(collect["bytes"]) is not int or collect["bytes"] < 0
                or type(collect["rejected_count"]) is not int or collect["rejected_count"] != 0
                or not is_hash(collect["sha256"]) or not absolute_path(collect["artifact_path"])):
            raise CasError("collect did not return an admissible artifact")
        inspected = read_inspect(inspect_json)
        if not inspected["ok"] or inspected["source_sha256"] != collect["sha256"]:
            raise CasError("inspect rejected the artifact or source hash disagrees with collect")
        artifact_hash = inspected["canonical_hash"]
        expected = inspected["repacked_sha256"]
        path = self.cas_path(artifact_hash)
        try:
            if digest_file(collect["artifact_path"]) != (collect["sha256"], collect["bytes"]):
                raise CasError("collect bytes or hash changed")
            with self.connection("BEGIN IMMEDIATE") as db:
                dirs = self._cas_directories(path)
                if any(p.is_symlink() for p in (path, *dirs)):
                    raise CasError("invalid CAS path")
                if path.exists():
                    if (not self._cas_file_ok(path) or digest_file(path)[0] != expected
                            or digest_file(inspected["repacked_path"])[0] != expected):
                        raise CasError("existing CAS object or repack differs")
                else:
                    # A missing indexed object is evidence of loss, even if a new copy is available.
                    if db.execute("SELECT 1 FROM cas_objects WHERE artifact_hash = ?", (artifact_hash,)).fetchone():
                        raise CasIntegrityError("indexed CAS object is missing")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    self._write_cas(path, inspected["repacked_path"], expected)
                for directory in (*dirs, self.root):
                    sync_directory(directory)
                row = db.execute("SELECT bytes_sha256 FROM cas_objects WHERE artifact_hash = ?",
                                 (artifact_hash,)).fetchone()
                if row is not None and row["bytes_sha256"] != expected:
                    raise CasIntegrityError("indexed CAS hash disagrees with repack")
                db.execute("INSERT OR IGNORE INTO cas_objects VALUES (?, ?)", (artifact_hash, expected))
        except CasError:
            raise
        except (OSError, ValueError) as exc:
            raise CasError("could not read or store artifact bytes") from exc
        return artifact_hash

    @staticmethod
    def _write_cas(path, repack, expected):
        stream = NamedTemporaryFile(dir=path.parent, delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                if digest_file(repack, stream)[0] != expected:
                    raise CasError("repacked byte hash mismatch")
                stream.flush()
                os.chmod(temp, 0o444)
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            if temp.exists():
                if os.name == "nt":
                    os.chmod(temp, 0o600)
                temp.unlink()

    @staticmethod
    def _has_pass(db, job, attempt_id, artifact_hash):
        evaluator_id = strict_loads(job["manifest"])["evaluator_id"]
        return db.execute(
            """SELECT 1 FROM verifications
               WHERE job_id = ? AND attempt_id = ? AND artifact_hash = ? AND evaluator_id = ?
                 AND status = 'pass' AND typeof(checks_total) = 'integer'
                 AND checks_total > 0 AND checks_passed = checks_total""",
            (job["job_id"], attempt_id, artifact_hash, evaluator_id),
        ).fetchone() is not None

    def promote(self, job_id, slot, attempt_id, artifact_hash):
        """Commit a bound, verified promotion or quarantine a conflicting slot."""
        if not isinstance(slot, str) or not PROMOTION_SLOT.fullmatch(slot):
            raise CasError("invalid promotion slot")
        if not isinstance(attempt_id, str) or not ATTEMPT_ID.fullmatch(attempt_id):
            raise CasError("invalid promotion attempt")
        if not is_hash(artifact_hash, HASH_REF):
            raise CasError("invalid canonical artifact hash")
        with self.connection("BEGIN IMMEDIATE") as db:
            job = self.job(db, job_id)
            current = db.execute("SELECT * FROM promotions WHERE job_id = ? AND slot = ?",
                                 (job_id, slot)).fetchone()
            if job["status"].startswith("quarantined("):
                raise CasError("job is quarantined")
            if current is not None and current["artifact_hash"] != artifact_hash:
                self._set_job_status(db, job, "quarantined(logic_error)")
                return {"status": "quarantined(logic_error)", "deduplicated": False}
            duplicate = current is not None
            bound_attempt = current["attempt_id"] if duplicate else attempt_id
            attempt = db.execute(
                """SELECT 1 FROM attempts
                   WHERE job_id = ? AND attempt_id = ? AND status = 'collected'
                     AND claim_status = 'valid' AND service_result = 'success' AND artifact_hash = ?
                     AND failure_category IS NULL""",
                (job_id, bound_attempt, artifact_hash),
            ).fetchone()
            if attempt is None or not self._has_pass(db, job, bound_attempt, artifact_hash):
                raise CasError("promotion requires an accepted attempt with a bound PASS")
            self._check_cas(db, artifact_hash)
            if duplicate:
                return {"status": "ok", "deduplicated": True}
            if job["status"] != "active":
                raise CasError("a new promotion requires an active job")
            db.execute("INSERT INTO promotions VALUES (?, ?, ?, ?)", (job_id, slot, artifact_hash, attempt_id))
            self.append_event(db, job_id, "artifact_promoted", slot=slot, attempt_id=attempt_id,
                              artifact_hash=artifact_hash)
            self.crash(6)
        self.crash(7)
        return {"status": "ok", "deduplicated": False}

    def recover_cas(self, inspect):
        """Commit confirmed quarantines before reporting an unconfirmed inspection."""
        mismatched = set()
        errors = []
        with self.connection() as db:
            promoted = {row[0] for row in db.execute("SELECT DISTINCT artifact_hash FROM promotions")}
            for artifact_hash in sorted(promoted):
                try:
                    path, digest = self._check_cas(db, artifact_hash)
                    try:
                        inspected = read_inspect(inspect(path))
                    except Exception as exc:
                        # An evaluator failure does not establish what happened to this object.
                        errors.append(exc)
                        continue
                    if inspected["source_sha256"] != digest or (
                        inspected["ok"] and inspected["canonical_hash"] != artifact_hash
                    ):
                        raise CasIntegrityError("CAS inspect disagrees with recorded hashes")
                    if not inspected["ok"]:
                        raise CasError("CAS inspect rejected a recorded object")
                    self._check_cas(db, artifact_hash)
                except CasIntegrityError:
                    mismatched.add(artifact_hash)
                except (CasError, OSError) as exc:
                    errors.append(exc)

        affected = set()
        if mismatched:
            with self.connection("BEGIN IMMEDIATE") as db:
                for row in db.execute("SELECT DISTINCT job_id, artifact_hash FROM promotions ORDER BY job_id"):
                    if row["artifact_hash"] not in mismatched or row["job_id"] in affected:
                        continue
                    job = self.job(db, row["job_id"])
                    if not job["status"].startswith("quarantined("):
                        self._set_job_status(db, job, "quarantined(integrity)")
                    affected.add(row["job_id"])
        if errors:
            raise errors[0]

        with self.connection() as db:
            promoted = {row[0] for row in db.execute("SELECT DISTINCT artifact_hash FROM promotions")}
        directory = self.root / "cas" / "sha256"
        orphans = []
        if directory.is_dir() and not directory.is_symlink() and not directory.parent.is_symlink():
            for prefix in directory.iterdir():
                if not re.fullmatch(r"[0-9a-f]{2}", prefix.name) or prefix.is_symlink() or not prefix.is_dir():
                    continue
                for path in prefix.iterdir():
                    ref = "sha256:" + path.name
                    if (is_hash(path.name) and prefix.name == path.name[:2]
                            and not path.is_symlink() and path.is_file() and ref not in promoted):
                        orphans.append(ref)
        return {"orphan_objects": sorted(orphans), "affected_jobs": sorted(affected)}

    def record_halt_status(self, confirmed):
        """Record a trusted HALT observation for status, without initiating HALT."""
        if type(confirmed) is not bool:
            raise StateError("HALT confirmation must be boolean")
        with self.connection("BEGIN IMMEDIATE") as db:
            self._record_halt_status(db, confirmed)

    def _record_halt_status(self, db, confirmed):
        db.execute(
            """INSERT INTO halt_status(singleton, confirmed) VALUES (1, ?)
               ON CONFLICT(singleton) DO UPDATE SET confirmed = excluded.confirmed
               WHERE halt_status.confirmed = 0""", (confirmed,),
        )
        self.append_event(db, None, "halt_observed", confirmed=confirmed)

    def quarantine_for_security(self, attempt_id):
        with self.connection("BEGIN IMMEDIATE") as db:
            row = self._attempt_state(db, attempt_id)
            self._record_halt_status(db, False)
            self._set_job_status(db, self.job(db, row["job_id"]), "quarantined(security_alert)")
            self._advance_attempt(db, attempt_id, row, "infra_error",
                                  row["failure_category"] or "sandbox_violation")

    def status(self):
        with self.connection("BEGIN") as db:
            halt = db.execute("SELECT confirmed FROM halt_status").fetchone()
            result = {"halted": halt is not None, "jobs": []}
            if halt is not None:
                result["halt"] = {"requested": True, "confirmed": bool(halt["confirmed"])}
                if not halt["confirmed"]:
                    result["halt"]["reason"] = "halt_unconfirmed"
            for row in db.execute("SELECT * FROM jobs ORDER BY rowid"):
                obj = strict_loads(row["manifest"])
                job = {key: row[key] for key in ("job_id", "request_key", "status", "stage", "round")}
                job.update({key: obj[key] for key in ("mode", "roles", "evaluator_id")})
                job["attempts"] = [dict(record) for record in db.execute(
                    """SELECT attempt_id, attempt_no, stage, role, adapter_id, status, failure_category, claim_status
                       FROM attempts WHERE job_id = ? ORDER BY attempt_no""", (row["job_id"],),
                )]
                job["verifications"] = [dict(record) for record in db.execute(
                    """SELECT verification_id, attempt_id, status, artifact_hash, evaluator_id, checks_total, checks_passed
                       FROM verifications WHERE job_id = ? ORDER BY rowid""", (row["job_id"],),
                )]
                job["promotions"] = [dict(record) for record in db.execute(
                    "SELECT slot, artifact_hash, attempt_id FROM promotions WHERE job_id = ? ORDER BY rowid",
                    (row["job_id"],),
                )]
                result["jobs"].append(job)
            return result


def submit_manifest(root, raw):
    """Validate and register a request once, returning the §6.1 result."""
    obj = decode_manifest(raw)
    return State(root).submit(obj)


VERDICTS = ("not_launched", "running", "exited", "infra_error", "uncertain")
STATUS_FIELDS = {
    "attempt_id", "user", "intent", "started", "stopped", "clean", "active", "verdict",
    "collected", "service_result", "exit_code", "output_tail", "load", "cgroup_procs", "user_procs",
}
VERIFY_FIELDS = (
    "schema_version", "verification_id", "attempt_id", "evaluator_id", "evaluator_version",
    "evaluator_hash", "sandbox_profile_id", "artifact_hash", "status", "checks_total",
    "checks_passed", "duration_ms", "evidence_ref",
)
VERIFY_FAILURES = {
    "fail": "task_failure", "invalid": "invalid_output", "timeout": "timeout", "infra_error": "infra_crash",
}
UNFINISHED = ("planned", "running", "exited")


def read_tool_json(raw):
    try:
        obj = strict_loads(raw)
        canonical_json(obj)
        return obj
    except ManifestError as exc:
        raise StateError("O05: invalid tool JSON") from exc


def status_errors(obj, attempt_id):
    if (not isinstance(obj, dict) or not obj.keys() <= STATUS_FIELDS
            or obj.get("attempt_id") != attempt_id or obj.get("verdict") not in VERDICTS
            or type(obj.get("clean")) is not bool):
        return ["O05: invalid supervisor status"]
    if obj["verdict"] == "exited":
        result, code = obj.get("service_result"), obj.get("exit_code")
        stopped = obj.get("stopped")
        if (not isinstance(result, str) or not result or "exit_code" not in obj
                or stopped != {"result": result, "exit_code": code}
                or type(stopped["exit_code"]) is not type(code)
                or (code is not None and (type(code) is not int or not 0 <= code < 2**63))
                or (result == "success" and (type(code) is not int or code != 0))):
            return ["O05: invalid stopped result"]
    return []


def verification_errors(obj, attempt_id, evaluator_id, artifact_hash):
    errors = field_errors(obj, VERIFY_FIELDS, "O05", "verification")
    if errors:
        return errors
    if (obj["schema_version"] != "0.1" or obj["attempt_id"] != attempt_id
            or obj["evaluator_id"] != evaluator_id or obj["artifact_hash"] != artifact_hash
            or not is_hash(obj["evaluator_hash"], HASH_REF)
            or obj["sandbox_profile_id"] not in ("driver", "scenario")
            or any(not isinstance(obj[key], str) or not obj[key].strip()
                   for key in ("verification_id", "evaluator_version", "evidence_ref"))):
        return ["O05: verification identity or binding is invalid"]
    if any(type(obj[key]) is not int or not 0 <= obj[key] < 2**63
           for key in ("checks_total", "checks_passed", "duration_ms")):
        return ["O05: verification counts or duration are invalid"]
    total, passed, status = obj["checks_total"], obj["checks_passed"], obj["status"]
    if (status not in ("pass", *VERIFY_FAILURES) or passed > total or (total == 0 and status != "invalid")
            or (status == "pass" and passed != total)):
        return ["O05: verification decision is inconsistent with check counts"]
    return []


class Recovery:
    """Reconcile durable checkpoints using the supervisor and evaluator contracts."""

    def __init__(self, state, environment, timeout):
        self.state = state
        self.environment = environment
        self.timeout = timeout

    def call(self, tool, *args, input_data=None, success=(0,)):
        executable = self.environment.get(tool)
        if not executable:
            raise StateError(f"O05: {tool} is required for {args[0]}")
        try:
            result = subprocess.run([executable, *map(str, args)], input=input_data,
                                    env=self.environment, capture_output=True, check=False,
                                    timeout=self.timeout if tool == "KB_EVALUATOR" else 120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StateError(f"O05: {tool} {args[0]} could not complete") from exc
        if result.returncode not in success:
            raise StateError(f"O05: {tool} {args[0]} exited {result.returncode}")
        return result

    def inspect(self, path):
        return self.call("KB_EVALUATOR", "inspect", path).stdout

    def reconcile(self, attempt):
        aid, previous = attempt["attempt_id"], attempt["status"]
        obj = read_tool_json(self.call("KB_SUPERVISOR", "status", aid).stdout)
        errors = status_errors(obj, aid)
        if errors:
            raise StateError(errors[0])
        verdict = obj["verdict"]
        if verdict != "running" and not obj["clean"]:
            self.state.quarantine_for_security(aid)
            return "infra_error"
        if verdict == "not_launched":
            self.state.advance_attempt(aid, "cancelled", failure_category="infra_crash")
            return "cancelled"
        if verdict == "uncertain":
            self.state.advance_attempt(aid, "uncertain", failure_category="uncertain")
            return "uncertain"
        if verdict == "infra_error":
            self.state.advance_attempt(aid, "infra_error", failure_category="infra_crash")
            return verdict
        if previous == "exited" and verdict == "running":
            raise StateError("O05: supervisor reports an exited attempt as running")
        if previous == "planned":
            self.state.advance_attempt(aid, "running")
            previous = "running"
        if verdict == "exited":
            stopped = obj["service_result"], obj["exit_code"]
            if previous == "running":
                self.state.advance_attempt(aid, "exited", stopped=stopped)
            else:
                with self.state.connection() as db:
                    db.execute("""UPDATE attempts SET service_result = ?, exit_status = ?
                                  WHERE attempt_id = ? AND status = 'exited' AND service_result IS NULL""",
                               (*stopped, aid))
        return verdict

    def recover(self):
        if self.state.status()["halted"]:
            return {"halted": True}
        report = self.state.recover_cas(self.inspect)
        with self.state.connection() as db:
            attempts = db.execute(
                """SELECT a.attempt_id, a.status FROM attempts a JOIN jobs j USING (job_id)
                   WHERE j.status = 'active' AND a.status IN ('planned','running','exited')
                   ORDER BY a.rowid""",
            ).fetchall()
            committed = db.execute(
                """SELECT DISTINCT j.job_id FROM jobs j JOIN promotions p USING (job_id)
                   WHERE j.status = 'active' AND j.stage = 'promote' AND p.slot LIKE 'final#%'""",
            ).fetchall()
        for attempt in attempts:
            self.reconcile(attempt)
            if self.state.status()["halted"]:
                return report
        for row in committed:
            self.state.set_job_status(row["job_id"], "promoted")
        return report

    def promote_verified(self, job_id, slot, aid, artifact_hash):
        try:
            return self.state.promote(job_id, slot, aid, artifact_hash)
        except CasIntegrityError:
            try:
                self.state.recover_cas(self.inspect)
            finally:
                # An object may have failed integrity before its first promotion.
                with self.state.connection("BEGIN IMMEDIATE") as db:
                    job = self.state.job(db, job_id)
                    if job["status"] == "active":
                        self.state._set_job_status(db, job, "quarantined(integrity)")
            return {"status": "quarantined(integrity)", "deduplicated": False}

    def start(self, job, manifest):
        adapter = manifest["roles"]["builder"]
        reference = manifest["input_ref"]
        path = self.state.root / "inputs" / (reference[7:] + ".tar")
        with path.open("rb") as source:
            data = source.read((64 << 20) + 1)
        if len(data) > 64 << 20 or sha256_ref(data) != reference:
            raise StateError("O05: frozen input does not match input_ref")
        aid = "att-" + uuid4().hex
        timeout = manifest["limits"]["timeout_seconds"]
        self.state.start_attempt(
            job["job_id"], aid, adapter, sha256_ref(job["manifest"]), reference,
            prepare=lambda key: self.call("KB_SUPERVISOR", "prepare", key, "kb-" + adapter, input_data=data),
            launch=lambda key: self.call("KB_SUPERVISOR", "launch", key, adapter, timeout),
        )

    def collect(self, attempt, limit):
        aid = attempt["attempt_id"]
        reply = self.call("KB_SUPERVISOR", "collect", aid, limit, success=(0, 5))
        obj = read_tool_json(reply.stdout)
        fields = ("status", "bytes", "sha256", "rejected_count", "artifact_path")
        if (field_errors(obj, fields, "O05", "collect") or type(obj["bytes"]) is not int
                or obj["bytes"] < 0 or type(obj["rejected_count"]) is not int or obj["rejected_count"] < 0):
            raise StateError("O05: invalid collect response")
        if (reply.returncode == 5 and obj["status"] == "too_large"
                and obj["artifact_path"] is None and obj["sha256"] is None):
            self.state.advance_attempt(aid, "collected", failure_category="invalid_output")
            return
        if (reply.returncode != 0 or obj["status"] != "ok" or obj["bytes"] > limit or not absolute_path(obj["artifact_path"])
                or not is_hash(obj["sha256"])):
            raise StateError("O05: invalid collect response")
        self.state.crash(4)
        raw = self.inspect(obj["artifact_path"])
        info = read_inspect(raw)
        if any(alert["kind"] in ("canary_hit", "secret_fingerprint_hit") for alert in info["security_alerts"]):
            self.state.quarantine_for_security(aid)
            return
        if info["source_sha256"] != obj["sha256"]:
            raise StateError("O05: inspect source hash disagrees with collect")
        if obj["rejected_count"] or not info["ok"]:
            self.state.advance_attempt(aid, "collected", failure_category="invalid_output")
            return
        artifact_hash = self.state.store_cas(obj, raw)
        self.state.crash(5)
        service = attempt["service_result"]
        failure = (("timeout" if service == "timeout" else "unclassified") if service != "success"
                   else ("invalid_output" if info["claim_status"] != "valid" else None))
        self.state.advance_attempt(aid, "collected", artifact_hash=artifact_hash,
                                   claim_status=info["claim_status"], failure_category=failure)

    def verify(self, manifest, attempt):
        jid, aid, artifact_hash = manifest["job_id"], attempt["attempt_id"], attempt["artifact_hash"]
        evaluator = manifest["evaluator_id"]
        with self.state.connection() as db:
            previous = db.execute(
                """SELECT status FROM verifications WHERE job_id = ? AND attempt_id = ?
                   AND evaluator_id = ? AND artifact_hash = ? ORDER BY rowid LIMIT 1""",
                (jid, aid, evaluator, artifact_hash),
            ).fetchone()
            if previous:
                return previous["status"]
            path, _ = self.state._check_cas(db, artifact_hash)
        obj = read_tool_json(self.call("KB_EVALUATOR", "verify", path, evaluator, aid).stdout)
        errors = verification_errors(obj, aid, evaluator, artifact_hash)
        if errors:
            raise StateError(errors[0])
        with self.state.connection("BEGIN IMMEDIATE") as db:
            db.execute(
                """INSERT INTO verifications
                   (schema_version, verification_id, attempt_id, evaluator_id, evaluator_version, evaluator_hash,
                    sandbox_profile_id, artifact_hash, status, checks_total, checks_passed, duration_ms,
                    evidence_ref, job_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*(obj[field] for field in VERIFY_FIELDS), jid),
            )
        self.state.crash(8)
        return obj["status"]

    def step(self, job):
        jid = job["job_id"]
        manifest = strict_loads(job["manifest"])
        if manifest["recipe_id"] != "single-v1":
            raise StateError("O05: run supports single-v1; the scheduler is implemented in O06")
        if job["status"] == "queued":
            self.state.set_job_status(jid, "active")
            return True
        with self.state.connection() as db:
            attempt = db.execute("SELECT * FROM attempts WHERE job_id = ? ORDER BY attempt_no DESC LIMIT 1",
                                 (jid,)).fetchone()
        if job["stage"] == "build":
            if attempt is None or attempt["status"] in ("uncertain", "infra_error", "cancelled"):
                attempt_limit = min(manifest["limits"]["max_attempts_per_stage"], 2)
                if attempt is not None and (manifest["mode"] != "engineering" or attempt["attempt_no"] >= attempt_limit):
                    self.state.set_job_status(jid, "failed")
                    return True
                deadline = manifest["deadline_at"]
                now = self.state.now or datetime.now(timezone.utc)
                if deadline is not None and now >= parse_timestamp(deadline, "deadline_at"):
                    self.state.set_job_status(jid, "blocked(deadline_guard)")
                    return True
                self.start(job, manifest)
            elif attempt["status"] in UNFINISHED:
                verdict = self.reconcile(attempt)
                if verdict == "exited" and attempt["status"] == "exited":
                    self.collect(attempt, manifest["limits"]["max_artifact_bytes"])
                elif verdict == "running" and attempt["status"] == "running":
                    return False
            elif attempt["failure_category"] is None:
                self.state.advance_stage(jid, "verify")
            else:
                self.state.set_job_status(jid, "failed")
        elif job["stage"] == "verify":
            status = self.verify(manifest, attempt)
            if status == "pass":
                self.state.advance_stage(jid, "promote")
            else:
                if attempt["failure_category"] is None:
                    self.state.record_attempt_failure(attempt["attempt_id"], VERIFY_FAILURES[status])
                self.state.set_job_status(jid, "failed")
        elif job["stage"] == "promote":
            result = self.promote_verified(jid, f"final#{job['round']}", attempt["attempt_id"], attempt["artifact_hash"])
            if result["status"] == "ok":
                self.state.set_job_status(jid, "promoted")
        else:
            raise StateError("O05: invalid single-v1 stage")
        return True

    def run(self, max_steps):
        self.recover()
        steps = 0
        while steps < max_steps and not self.state.status()["halted"]:
            with self.state.connection() as db:
                job = db.execute("SELECT * FROM jobs WHERE status IN ('queued','active') ORDER BY rowid LIMIT 1").fetchone()
            if job is None or not self.step(job):
                break
            steps += 1
        if self.state.status().get("halt", {}).get("reason") == "halt_unconfirmed":
            raise StateError("O05: halt_unconfirmed")
        return {"steps": steps}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("submit").add_argument("manifest", type=Path)
    commands.add_parser("status").add_argument("--json", action="store_true", required=True)
    commands.add_parser("recover")
    run = commands.add_parser("run")
    run.add_argument("--until-idle", action="store_true", required=True)
    run.add_argument("--max-steps", type=int, default=2**63 - 1)
    args = parser.parse_args(argv)
    try:
        config = read_environment(os.environ)
        if args.command == "submit":
            result = submit_manifest(args.root, args.manifest.read_bytes())
        else:
            if args.command == "run" and args.max_steps < 0:
                raise ManifestError("O05: --max-steps must be nonnegative")
            state = State(args.root, now=config["KB_NOW"], crash=config.get("KB_CRASHPOINT"))
            if args.command in ("run", "recover"):
                controller = Recovery(state, os.environ, config["KB_EVAL_TIMEOUT_S"])
                result = controller.recover() if args.command == "recover" else controller.run(args.max_steps)
            else:
                result = state.status() if args.command == "status" else {}
    except ManifestError as exc:
        print(exc, file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error, StateError) as exc:
        print(f"M11: orchestrator state error ({exc})", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
