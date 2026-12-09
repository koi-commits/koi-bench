"""Benchmark data contract validators (docs/benchmark/contract.md). Standard library only.

Not part of the trusted base (g0/). Rules follow spec §4.8, §8.3, §8.4, §10 and the rc5 relay
(g0/kb-relay g2() and pilot()). Unknown fields are rejected everywhere.

Every validator returns a list of problems (empty list = valid) and never raises, whatever JSON value it is
given: types are checked first (bool is not an int), then set membership and regular expressions.
Every problem string starts with the contract rule id and a colon, e.g. "T09: missing check/expected.json".
External input must enter through loads_strict().
"""
import hashlib
import json
import math
import os
import re

DIMENSIONS = ("engineering", "long_horizon", "math", "troubleshooting", "research_decision", "tool_use",
              "communication")
FAILURE_CATEGORIES = (None, "task_failure", "timeout", "invalid_output", "quota_exhausted", "auth_error",
                      "provider_unavailable", "uncertain", "unclassified", "infra_crash", "sandbox_violation",
                      "policy_denied", "deadline_guard")
CLAIM_VALUES = (None, "completed", "partial", "blocked", "failed")
CLAIM_STATUS = (None, "valid", "absent", "malformed")
OUTCOMES = (None, "exited_ok", "failed", "invalid_output", "infra_error")
VERIFICATIONS = ("pass", "fail", "invalid", "inconclusive", "not_judged")
ADAPTER_TRACK = {"claude": "S-A", "codex": "S-B"}      # track C is reserved (E01) and always rejected
ADAPTER_FAMILY = {"claude": "anthropic", "codex": "openai"}
CONTAMINATION_KEYS = ("training_data", "task_exposure", "same_family_style", "cross_session_memory")
CONTAMINATION_VALUE = re.compile(r"unknown|n/a|(not_detected|detected)\([^()\s][^()]*\)")
TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,47}")
TASK_KEY = re.compile(r"(claude|codex):([a-z0-9][a-z0-9-]{2,47})")
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
SHA256_PREFIXED = re.compile(r"sha256:[0-9a-f]{64}")

RECORD_REQUIRED = ("run_id", "task_key", "task_id", "task_version", "dimension", "author_family", "adapter",
                   "repeat", "track", "dataset_split", "attempt_id", "outcome", "failure_category", "claim",
                   "claim_status", "verification", "duration_s", "contamination")
RECORD_OPTIONAL = ("exposure_status", "reference_solution_hash", "evaluator_version")
DEVSET_KEYS = ("frozen", "frozen_at", "tasks", "minimum_target", "meets_minimum")
DEVSET_TASK_KEYS = ("author_family", "source", "valid", "errors", "self_test", "task")
TASK_KEYS = ("schema_version", "task_id", "version", "dimension", "check_type", "title")
SELF_TEST_DRIVER = {"ref": "pass", "wrong": "fail"}
SELF_TEST_ANSWER = {"ok": True, "expected_judges": "pass", "wrong_judges": "fail"}


class StrictJSONError(ValueError):
    pass


_FAIL = object()   # sentinel: a file could not be read or parsed (distinct from a parsed JSON null)


def loads_strict(data):
    """Parse external JSON (bytes or str). Rejected: duplicate keys, NaN/Infinity/-Infinity, and floats that
    overflow to infinity (1e999). Raises ValueError (StrictJSONError or json/Unicode errors) on any problem."""
    def pairs(items):
        d = {}
        for k, v in items:
            if k in d:
                raise StrictJSONError("duplicate key: %r" % k)
            d[k] = v
        return d

    def bad_const(c):
        raise StrictJSONError("non-standard number: %s" % c)

    def parse_float(s):
        v = float(s)
        if not math.isfinite(v):
            raise StrictJSONError("number out of range: %s" % s[:40])
        return v
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    try:
        return json.loads(data, object_pairs_hook=pairs, parse_constant=bad_const, parse_float=parse_float)
    except RecursionError:
        raise StrictJSONError("nesting too deep") from None


# ---------------------------------------------------------------- type helpers (no exceptions on any input)
def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _is_num(x):
    return (isinstance(x, (int, float)) and not isinstance(x, bool)) and (not isinstance(x, float) or math.isfinite(x))


def _is_str(x):
    return isinstance(x, str) and x != ""


def _in(x, allowed):
    """Membership that is safe for unhashable and mistyped values (True is not 1, 1.0 is not 1)."""
    return any(type(x) is type(a) and x == a for a in allowed)


def _match(rx, x):
    return isinstance(x, str) and rx.fullmatch(x) is not None


def _nonstr_key(obj):
    """repr of the first non-string dict key anywhere inside obj, or None. Cannot happen for data parsed by
    loads_strict (JSON keys are strings); a defensive check so that no validator crashes on it."""
    stack, seen = [obj], set()
    while stack:
        x = stack.pop()
        if isinstance(x, (dict, list)):
            if id(x) in seen:
                continue
            seen.add(id(x))
        if isinstance(x, dict):
            for k, v in x.items():
                if not isinstance(k, str):
                    return repr(k)[:60]
                stack.append(v)
        elif isinstance(x, list):
            stack.extend(x)
    return None


def _x03(obj):
    k = _nonstr_key(obj)
    return [] if k is None else ["X03: non-string key %s" % k]


def _keys(obj, rule, required, optional=(), prefix=""):
    allowed = set(required) | set(optional)
    errs = ["%s: %sunknown field %s" % (rule, prefix, repr(k)[:60]) for k in sorted(obj) if k not in allowed]
    errs += ["%s: %smissing field %s" % (rule, prefix, k) for k in required if k not in obj]
    return errs


def _reprefix(errs, ctx):
    """'R02: run_id' -> 'R02: <ctx>run_id' (the rule id stays first)."""
    out = []
    for e in errs:
        rule, _, rest = e.partition(": ")
        out.append("%s: %s%s" % (rule, ctx, rest))
    return out


# ---------------------------------------------------------------- task.json
def validate_task_json(t):
    """Problems with a parsed task.json (spec §8.3)."""
    if not isinstance(t, dict):
        return ["T01: task.json is not an object"]
    errs = _x03(t)
    if errs:
        return errs
    errs = _keys(t, "T01", TASK_KEYS, prefix="task.json: ")
    if errs:
        return errs
    if t["schema_version"] != "0.1" or not isinstance(t["schema_version"], str):
        errs.append("T02: schema_version must be the string \"0.1\"")
    if not _match(TASK_ID, t["task_id"]):
        errs.append("T03: task_id format")
    if not _is_int(t["version"]) or t["version"] < 1:
        errs.append("T05: version must be an integer >= 1")
    if not _in(t["dimension"], DIMENSIONS):
        errs.append("T06: dimension")
    if not _in(t["check_type"], ("driver", "answer")):
        errs.append("T07: check_type")
    if not _is_str(t["title"]) or len(t["title"]) > 200:
        errs.append("T08: title must be a non-empty string of at most 200 characters")
    return errs


def _canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def _load_json_file(path, label, errs, missing_rule):
    """Parsed JSON, or _FAIL (with an error appended) if the file is missing, unreadable or not strict JSON.
    A file that parses to JSON null returns None, which is a value like any other."""
    if not os.path.isfile(path):
        errs.append("%s: missing %s" % (missing_rule, label))
        return _FAIL
    try:
        with open(path, "rb") as f:
            return loads_strict(f.read())
    except (OSError, ValueError) as e:
        errs.append("T15: %s is not strict JSON (%s)" % (label, type(e).__name__))
        return _FAIL


def _has_file(d):
    return os.path.isdir(d) and any(files for _r, _ds, files in os.walk(d))


def validate_task_dir(path):
    """Problems with a task package directory tasks/<task_id>/ (spec §8.3). Static checks only: the
    reference/wrong-solution self-test of driver tasks needs code execution (B03)."""
    try:
        path = os.fspath(path)
    except TypeError:
        path = None
    if not isinstance(path, str):
        return ["T00: path must be a str or os.PathLike"]
    errs = []
    t = _load_json_file(os.path.join(path, "task.json"), "task.json", errs, "T09")
    if t is _FAIL:
        return errs
    errs += validate_task_json(t)
    ctype = t.get("check_type") if isinstance(t, dict) else None
    if isinstance(t, dict) and isinstance(t.get("task_id"), str) and t["task_id"] != os.path.basename(os.path.abspath(path)):
        errs.append("T04: task_id does not match directory name")
    if not os.path.isfile(os.path.join(path, "prompt.md")):
        errs.append("T09: missing prompt.md")
    if not os.path.isdir(os.path.join(path, "input")):
        errs.append("T09: missing input/")
    expected = _load_json_file(os.path.join(path, "check", "expected.json"), "check/expected.json", errs, "T09")
    if ctype == "driver":
        if not os.path.isfile(os.path.join(path, "check", "driver.py")):
            errs.append("T10: missing check/driver.py")
        _load_json_file(os.path.join(path, "check", "cases.json"), "check/cases.json", errs, "T10")
        for name in ("check/ref", "check/wrong"):
            if not _has_file(os.path.join(path, name)):
                errs.append("T10: missing or empty " + name)
        if expected is not _FAIL and not (isinstance(expected, dict) and list(expected) == ["results"]
                                          and isinstance(expected["results"], list) and expected["results"]):
            errs.append('T12: check/expected.json must be {"results": [non-empty list]}')
    elif ctype == "answer":
        wrong = _load_json_file(os.path.join(path, "check", "wrong_answer.json"), "check/wrong_answer.json", errs, "T11")
        expected_ok = isinstance(expected, dict) and list(expected) == ["answer"] and expected["answer"] is not None
        if expected is not _FAIL and not expected_ok:
            errs.append('T12: check/expected.json must be {"answer": <non-null>}')
        wrong_ok = isinstance(wrong, dict) and list(wrong) == ["answer"] and wrong["answer"] is not None
        if wrong is not _FAIL and not wrong_ok:
            errs.append('T13: check/wrong_answer.json must be {"answer": <non-null>}')
        if expected_ok and wrong_ok and _canon(expected["answer"]) == _canon(wrong["answer"]):
            errs.append("T14: wrong answer is semantically equal to the expected answer")
    return errs


# ---------------------------------------------------------------- contamination and run records
def validate_contamination(c):
    if not isinstance(c, dict):
        return ["R20: contamination is not an object"]
    errs = _x03(c)
    if errs:
        return errs
    errs = _keys(c, "R20", CONTAMINATION_KEYS, prefix="contamination: ")
    for k in CONTAMINATION_KEYS:
        if k in c and not _match(CONTAMINATION_VALUE, c[k]):
            errs.append("R21: contamination.%s has a bad value" % k)
    return errs


def validate_run_record(obj):
    """Problems with one run record (spec §4.8, §8.4, §10 and the rc5 pilot() row)."""
    if not isinstance(obj, dict):
        return ["R01: record is not an object"]
    errs = _x03(obj)
    if errs:
        return errs
    errs = _keys(obj, "R01", RECORD_REQUIRED, RECORD_OPTIONAL)
    if errs:
        return errs
    if not _match(RUN_ID, obj["run_id"]):
        errs.append("R02: run_id format")
    if not _match(TASK_ID, obj["task_id"]):
        errs.append("R04: task_id format")
    m = TASK_KEY.fullmatch(obj["task_key"]) if isinstance(obj["task_key"], str) else None
    if m is None or m.group(2) != obj["task_id"]:
        errs.append("R04: task_key must be <claude|codex>:<task_id> with the same task_id")
    elif obj["author_family"] != ADAPTER_FAMILY[m.group(1)]:
        errs.append("R05: author_family does not match task_key prefix")
    if not _is_str(obj["author_family"]):
        errs.append("R05: author_family must be a non-empty string")
    if not _is_int(obj["task_version"]) or obj["task_version"] < 1:
        errs.append("R06: task_version must be an integer >= 1")
    if not _in(obj["dimension"], DIMENSIONS):
        errs.append("R07: dimension")
    if not isinstance(obj["adapter"], str) or obj["adapter"] not in ADAPTER_TRACK:
        errs.append("R08: adapter")
    elif obj["track"] != ADAPTER_TRACK[obj["adapter"]]:
        errs.append("R10: track does not match adapter")
    if not _in(obj["track"], ("S-A", "S-B")):
        errs.append("R10: track")
    if not _is_int(obj["repeat"]) or obj["repeat"] < 0:
        errs.append("R09: repeat must be an integer >= 0")
    if obj["dataset_split"] != "development" or not isinstance(obj["dataset_split"], str):
        errs.append("R11: dataset_split must be development")
    if not _is_str(obj["attempt_id"]):
        errs.append("R12: attempt_id must be a non-empty string")
    if not _in(obj["outcome"], OUTCOMES):
        errs.append("R13: outcome")
    if not _in(obj["failure_category"], FAILURE_CATEGORIES):
        errs.append("R14: failure_category")
    if not _in(obj["claim"], CLAIM_VALUES):
        errs.append("R15: claim")
    if not _in(obj["claim_status"], CLAIM_STATUS):
        errs.append("R16: claim_status")
    if not _in(obj["verification"], VERIFICATIONS):
        errs.append("R17: verification")
    if not _is_int(obj["duration_s"]) or obj["duration_s"] < 0:
        errs.append("R18: duration_s must be an integer >= 0")
    if "exposure_status" in obj and (not _is_str(obj["exposure_status"]) or len(obj["exposure_status"]) > 200):
        errs.append("R19: exposure_status must be a non-empty string of at most 200 characters")
    if "reference_solution_hash" in obj and not _match(SHA256_PREFIXED, obj["reference_solution_hash"]):
        errs.append("R19: reference_solution_hash must be sha256:<64 hex>")
    if "evaluator_version" in obj and (not _is_str(obj["evaluator_version"]) or len(obj["evaluator_version"]) > 200):
        errs.append("R19: evaluator_version must be a non-empty string of at most 200 characters")
    return errs + validate_contamination(obj["contamination"])


def validate_run_log(records):
    """Whole run log: every record valid and run_id unique. (Append-only is a property of how the log is
    written, not of its content, see contract §3.)"""
    if not isinstance(records, list):
        return ["R03: run log is not a list"]
    errs, seen = [], set()
    for i, r in enumerate(records):
        errs += _reprefix(validate_run_record(r), "record %d: " % i)
        rid = r.get("run_id") if isinstance(r, dict) else None
        if isinstance(rid, str):
            if rid in seen:
                errs.append("R03: record %d: duplicate run_id %s" % (i, rid))
            seen.add(rid)
    return errs


# ---------------------------------------------------------------- frozen Development Set
def devset_bytes(obj):
    """Serialization the relay hashes at freeze time: json.dumps(devset, sort_keys=True), UTF-8."""
    return json.dumps(obj, sort_keys=True).encode()


def _validate_self_test(st, check_type):
    want = SELF_TEST_DRIVER if check_type == "driver" else SELF_TEST_ANSWER
    if not isinstance(st, dict):
        return ["D13: self_test is not an object"]
    errs = _keys(st, "D13", tuple(want), prefix="self_test: ")
    if errs:
        return errs
    return ["D13: self_test.%s must be %r" % (k, v) for k, v in want.items() if not _in(st[k], (v,))]


def _validate_devset_task(key, meta):
    p = "task %s: " % (key if isinstance(key, str) else repr(key)[:60])
    m = TASK_KEY.fullmatch(key) if isinstance(key, str) else None
    errs = [] if m else ["D07: " + p + "key must be <claude|codex>:<task_id>"]
    if not isinstance(meta, dict):
        return errs + ["D08: " + p + "not an object"]
    shape = _keys(meta, "D08", DEVSET_TASK_KEYS, prefix=p)
    if shape:
        return errs + shape
    if m and meta["author_family"] != ADAPTER_FAMILY[m.group(1)]:
        errs.append("D09: " + p + "author_family does not match key prefix")
    if not _match(SHA256_PREFIXED, meta["source"]):
        errs.append("D10: " + p + "source must be sha256:<64 hex>")
    if meta["valid"] is not True:
        errs.append("D11: " + p + "valid is not true")
    if not (isinstance(meta["errors"], list) and not meta["errors"]):
        errs.append("D12: " + p + "errors must be an empty list")
    t = meta["task"]
    errs += ["D14: %s%s" % (p, e) for e in validate_task_json(t)]
    if isinstance(t, dict):
        if m and t.get("task_id") != m.group(2):
            errs.append("D14: " + p + "key does not match task_id")
        if _in(t.get("check_type"), ("driver", "answer")):
            errs += _reprefix(_validate_self_test(meta["self_test"], t["check_type"]), p)
    return errs


def validate_devset(obj, sha256):
    """Problems with a frozen Development Set and its recorded SHA-256 (64 lowercase hex)."""
    if not isinstance(obj, dict):
        return ["D01: devset is not an object"]
    errs = _x03(obj)
    if errs:
        return errs
    errs = _keys(obj, "D01", DEVSET_KEYS)
    if errs:
        return errs
    if obj["frozen"] is not True:
        errs.append("D02: frozen must be true")
    fa = obj["frozen_at"]
    if not (_is_num(fa) or _is_str(fa)):
        errs.append("D03: frozen_at must be a finite number or a non-empty string")
    mt = obj["minimum_target"]
    if not _is_int(mt) or mt < 1:
        errs.append("D04: minimum_target must be an integer >= 1")
    tasks = obj["tasks"]
    if not isinstance(tasks, dict) or not tasks:
        errs.append("D06: tasks must be a non-empty object")
        tasks = {}
    if not isinstance(obj["meets_minimum"], bool) or (_is_int(mt) and obj["meets_minimum"] != (len(tasks) >= mt)):
        errs.append("D05: meets_minimum must be a bool equal to len(tasks) >= minimum_target")
    for key in sorted(tasks):
        errs += _validate_devset_task(key, tasks[key])
    if not _match(SHA256_HEX, sha256):
        errs.append("D15: sha256 must be 64 lowercase hex")
    elif hashlib.sha256(devset_bytes(obj)).hexdigest() != sha256:
        errs.append("D16: sha256 does not match devset content")
    return errs
