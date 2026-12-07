"""Benchmark data contract validators (docs/benchmark/contract.md). Standard library only.

Not part of the trusted base (g0/). Rules follow spec §4.8, §8.3, §10 and the rc5 relay
(g0/kb-relay pilot()). Unknown fields are rejected everywhere.
"""
import hashlib
import json
import re

DIMENSIONS = {"engineering", "long_horizon", "math", "troubleshooting", "research_decision", "tool_use",
              "communication"}
FAILURE_CATEGORIES = {None, "task_failure", "timeout", "invalid_output", "quota_exhausted", "auth_error",
                      "provider_unavailable", "uncertain", "unclassified", "infra_crash", "sandbox_violation",
                      "policy_denied", "deadline_guard"}
CLAIM_VALUES = {None, "completed", "partial", "blocked", "failed"}
CLAIM_STATUS = {None, "valid", "absent", "malformed"}
OUTCOMES = {None, "exited_ok", "failed", "invalid_output", "infra_error"}
VERIFICATIONS = {"pass", "fail", "invalid", "inconclusive", "not_judged"}
ADAPTER_TRACK = {"claude": "S-A", "codex": "S-B"}
TRACKS = {"S-A", "S-B", "C"}
CONTAMINATION_KEYS = ("training_data", "task_exposure", "same_family_style", "cross_session_memory")
CONTAMINATION_VALUE = re.compile(r"unknown|n/a|(not_detected|detected)\([^()\s][^()]*\)")
TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,47}")
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

RECORD_REQUIRED = {"run_id", "task_key", "task_id", "task_version", "dimension", "author_family", "adapter",
                   "repeat", "track", "dataset_split", "attempt_id", "outcome", "failure_category", "claim",
                   "claim_status", "verification", "duration_s", "contamination"}
RECORD_OPTIONAL = {"exposure_status", "reference_solution_hash", "evaluator_version"}
DEVSET_KEYS = {"frozen", "frozen_at", "tasks", "minimum_target", "meets_minimum"}
DEVSET_TASK_KEYS = {"author_family", "source", "valid", "errors", "self_test", "task"}
TASK_KEYS = {"schema_version", "task_id", "version", "dimension", "check_type", "title"}


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _str(x):
    return isinstance(x, str) and x != ""


def validate_task_json(t):
    """Return a list of problems with a parsed task.json (spec §8.3)."""
    if not isinstance(t, dict):
        return ["task.json: not an object"]
    errs = ["task.json: unknown field %s" % k for k in sorted(set(t) - TASK_KEYS)]
    errs += ["task.json: missing field %s" % k for k in sorted(TASK_KEYS - set(t))]
    if errs:
        return errs
    if t["schema_version"] != "0.1":
        errs.append("schema_version")
    if not isinstance(t["task_id"], str) or not TASK_ID.fullmatch(t["task_id"]):
        errs.append("task_id")
    if not _int(t["version"]) or t["version"] < 1:
        errs.append("version")
    if t["dimension"] not in DIMENSIONS:
        errs.append("dimension")
    if t["check_type"] not in ("driver", "answer"):
        errs.append("check_type")
    if not isinstance(t["title"], str) or not t["title"] or len(t["title"]) > 200:
        errs.append("title")
    return errs


def validate_contamination(c):
    if not isinstance(c, dict):
        return ["contamination: not an object"]
    errs = ["contamination: unknown field %s" % k for k in sorted(set(c) - set(CONTAMINATION_KEYS))]
    for k in CONTAMINATION_KEYS:
        if k not in c:
            errs.append("contamination: missing %s" % k)
        elif not isinstance(c[k], str) or not CONTAMINATION_VALUE.fullmatch(c[k]):
            errs.append("contamination.%s: bad value" % k)
    return errs


def validate_run_record(obj):
    """Return a list of problems with one run record; empty list means valid."""
    if not isinstance(obj, dict):
        return ["record: not an object"]
    errs = ["unknown field %s" % k for k in sorted(set(obj) - RECORD_REQUIRED - RECORD_OPTIONAL)]
    errs += ["missing field %s" % k for k in sorted(RECORD_REQUIRED - set(obj))]
    if errs:
        return errs
    if not isinstance(obj["run_id"], str) or not RUN_ID.fullmatch(obj["run_id"]):
        errs.append("run_id")
    if not isinstance(obj["task_id"], str) or not TASK_ID.fullmatch(obj["task_id"]):
        errs.append("task_id")
    if not _str(obj["task_key"]) or not obj["task_key"].endswith(":" + str(obj["task_id"])):
        errs.append("task_key")
    if not _int(obj["task_version"]) or obj["task_version"] < 1:
        errs.append("task_version")
    if obj["dimension"] not in DIMENSIONS:
        errs.append("dimension")
    if not _str(obj["author_family"]):
        errs.append("author_family")
    if obj["adapter"] not in ADAPTER_TRACK:
        errs.append("adapter")
    if not _int(obj["repeat"]) or obj["repeat"] < 0:
        errs.append("repeat")
    if obj["track"] not in TRACKS or (obj["adapter"] in ADAPTER_TRACK and obj["track"] != ADAPTER_TRACK[obj["adapter"]]):
        errs.append("track")
    if obj["dataset_split"] != "development":
        errs.append("dataset_split")
    if not _str(obj["attempt_id"]):
        errs.append("attempt_id")
    if obj["outcome"] not in OUTCOMES:
        errs.append("outcome")
    if obj["failure_category"] not in FAILURE_CATEGORIES:
        errs.append("failure_category")
    if obj["claim"] not in CLAIM_VALUES:
        errs.append("claim")
    if obj["claim_status"] not in CLAIM_STATUS:
        errs.append("claim_status")
    if obj["verification"] not in VERIFICATIONS:
        errs.append("verification")
    if not _int(obj["duration_s"]) or obj["duration_s"] < 0:
        errs.append("duration_s")
    for k in ("exposure_status", "reference_solution_hash", "evaluator_version"):
        if k in obj and not _str(obj[k]):
            errs.append(k)
    return errs + validate_contamination(obj["contamination"])


def validate_run_log(records):
    """Whole run log: every record valid and run_id unique (the log itself is append-only, see contract §3)."""
    errs, seen = [], set()
    for i, r in enumerate(records):
        errs += ["record %d: %s" % (i, e) for e in validate_run_record(r)]
        rid = r.get("run_id") if isinstance(r, dict) else None
        if rid in seen:
            errs.append("record %d: duplicate run_id %s" % (i, rid))
        seen.add(rid)
    return errs


def devset_bytes(obj):
    """Serialization the relay hashes at freeze time: json.dumps(devset, sort_keys=True), UTF-8."""
    return json.dumps(obj, sort_keys=True).encode()


def validate_devset(obj, sha256):
    """Return a list of problems with a frozen Development Set and its recorded SHA-256 (hex)."""
    if not isinstance(obj, dict):
        return ["devset: not an object"]
    errs = ["unknown field %s" % k for k in sorted(set(obj) - DEVSET_KEYS)]
    errs += ["missing field %s" % k for k in sorted(DEVSET_KEYS - set(obj))]
    if errs:
        return errs
    if obj["frozen"] is not True:
        errs.append("frozen")
    if not isinstance(obj["frozen_at"], (int, str)) or isinstance(obj["frozen_at"], bool):
        errs.append("frozen_at")
    if not _int(obj["minimum_target"]) or obj["minimum_target"] < 1:
        errs.append("minimum_target")
    tasks = obj["tasks"]
    if not isinstance(tasks, dict) or not tasks:
        errs.append("tasks: empty or not an object")
        tasks = {}
    if obj["meets_minimum"] is not (len(tasks) >= obj["minimum_target"] if _int(obj["minimum_target"]) else None):
        errs.append("meets_minimum")
    for key, meta in sorted(tasks.items()):
        if not isinstance(meta, dict):
            errs.append("task %s: not an object" % key)
            continue
        errs += ["task %s: unknown field %s" % (key, k) for k in sorted(set(meta) - DEVSET_TASK_KEYS)]
        if meta.get("valid") is not True:
            errs.append("task %s: valid is not true" % key)
        if not _str(meta.get("author_family")) or not _str(meta.get("source")):
            errs.append("task %s: author_family/source" % key)
        t = meta.get("task")
        errs += ["task %s: %s" % (key, e) for e in validate_task_json(t)]
        if isinstance(t, dict) and not str(key).endswith(":" + str(t.get("task_id"))):
            errs.append("task %s: key does not match task_id" % key)
    if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        errs.append("sha256: not 64 lowercase hex")
    elif hashlib.sha256(devset_bytes(obj)).hexdigest() != sha256:
        errs.append("sha256: does not match devset content")
    return errs
