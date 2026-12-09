"""Offline tests for the benchmark task/record contract (docs/benchmark/contract.md).

Every check name starts with a rule id from the contract's rule-to-test table (T/D/R/X numbers);
the final check verifies that the table and the tests agree. Every counterexample asserts that the error list is
non-empty AND that every error starts with the target rule id (starts_with), so a counterexample cannot pass
because of an unrelated rule.
Part 1 drives g0/lib/kb_evaltool.py (task-validate, answer-selftest) over tests/fixtures/tasks (Linux only).
Part 2 exercises benchmark/records.py (pure functions, no execution of task code).
"""
import copy, hashlib, json, math, os, pathlib, re, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)
from benchmark import records as R

TASKS = os.path.join(HERE, "fixtures", "tasks")
BENCH = os.path.join(HERE, "fixtures", "benchmark")
EVALTOOL = os.path.join(ROOT, "g0", "lib", "kb_evaltool.py")
CONTRACT = os.path.join(ROOT, "docs", "benchmark", "contract.md")

fails = 0
NAMES = []
def check(name, cond, detail=""):
    global fails
    NAMES.append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)))
    fails += 0 if cond else 1

def starts_with(errs, rule):
    """Non-empty list of errors, all of which start with '<rule>: '."""
    return isinstance(errs, list) and errs != [] and all(isinstance(e, str) and e.startswith(rule + ": ") for e in errs)

def evt(*args):
    env = dict(os.environ, KB_ALLOW_ROOT_FOR_TESTS="1")
    p = subprocess.run([sys.executable, EVALTOOL] + list(args), capture_output=True, env=env, timeout=60)
    return json.loads(p.stdout)

# ------------------------------------------------------------------ part 1: kb_evaltool over the fixtures (Linux)
def evaltool_tests():
    for tid in ("drv-sum-list", "ans-count-vowels"):
        v = evt("task-validate", "--dir", os.path.join(TASKS, tid))
        check("T18 task-validate accepts %s" % tid, v["ok"] is True and v["task"]["task_id"] == tid, v)
    for tid, why in (("bad-missing-file", "wrong_answer.json"), ("bad-dimension", "dimension"),
                     ("bad-unknown-field", "keys")):
        v = evt("task-validate", "--dir", os.path.join(TASKS, tid))
        check("T18 task-validate rejects %s" % tid, v["ok"] is False and any(why in e for e in v["errors"]), v)
    v = evt("task-validate", "--dir", os.path.join(TASKS, "bad-wrong-equals-expected"))
    check("T18 task-validate passes the structure of bad-wrong-equals-expected", v["ok"] is True, v)
    d = os.path.join(TASKS, "ans-count-vowels", "check")
    st = evt("answer-selftest", "--expected", os.path.join(d, "expected.json"), "--wrong", os.path.join(d, "wrong_answer.json"))
    check("T17 answer-selftest accepts a distinct wrong answer", st["ok"] is True, st)
    d = os.path.join(TASKS, "bad-wrong-equals-expected", "check")
    raw_differ = open(os.path.join(d, "expected.json"), "rb").read() != open(os.path.join(d, "wrong_answer.json"), "rb").read()
    st = evt("answer-selftest", "--expected", os.path.join(d, "expected.json"), "--wrong", os.path.join(d, "wrong_answer.json"))
    check("T17 answer-selftest rejects a semantically equal wrong answer (bytes differ)", raw_differ and st["ok"] is False, st)

# ------------------------------------------------------------------ part 2a: task packages (static checks)
TMP_ROOT = tempfile.mkdtemp()
_n = [0]

def variant(base, edit, name=None):
    """Copy a fixture package into a fresh temp dir. The copy keeps the fixture's name (= its task_id) unless
    `name` is given, so an unmodified copy of a valid package is valid and a variant can only fail on its edit."""
    _n[0] += 1
    dst = os.path.join(TMP_ROOT, str(_n[0]), name or base)
    shutil.copytree(os.path.join(TASKS, base), dst)
    edit(dst)
    return dst

def tj(d, **kw):
    p = os.path.join(d, "task.json")
    t = json.load(open(p, encoding="utf-8"))
    for k, v in kw.items():
        if v is KeyError:
            del t[k]
        else:
            t[k] = v
    json.dump(t, open(p, "w", encoding="utf-8"))

def rm(d, rel):
    p = os.path.join(d, rel)
    shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)

def write(d, rel, text):
    open(os.path.join(d, rel), "wb").write(text if isinstance(text, bytes) else text.encode("utf-8"))

def read(d, rel):
    return open(os.path.join(d, rel), "rb").read()

def task_dir_tests():
    A, D = "ans-count-vowels", "drv-sum-list"
    def ok(rid, label, base, edit, name=None):
        e = R.validate_task_dir(variant(base, edit, name))
        check("%s %s accepted" % (rid, label), e == [], e)
    def bad(rid, label, base, edit, name=None):
        e = R.validate_task_dir(variant(base, edit, name))
        check("%s %s rejected" % (rid, label), starts_with(e, rid), e)
    for tid in (A, D):
        e = R.validate_task_dir(os.path.join(TASKS, tid))
        check("T01 valid package accepted: %s" % tid, e == [], e)
        ok("T01", "unmodified copy of %s in a same-named temp dir" % tid, tid, lambda d: None)
    check("T01 pathlib.Path argument accepted", R.validate_task_dir(pathlib.Path(TASKS) / A) == [])
    for tid, rid in (("bad-missing-file", "T11"), ("bad-dimension", "T06"), ("bad-unknown-field", "T01"),
                     ("bad-wrong-equals-expected", "T14")):
        e = R.validate_task_dir(os.path.join(TASKS, tid))
        check("%s fixture %s rejected by validate_task_dir" % (rid, tid), starts_with(e, rid), e)
    # T00: argument that is not a path
    for label, v in (("None", None), ("int", 5), ("bytes", b"x"), ("list", ["a"]), ("dict", {}), ("float", 1.5)):
        try:
            e = R.validate_task_dir(v)
        except Exception as ex:  # noqa: BLE001
            e = "raised %s" % type(ex).__name__
        check("T00 non-path argument %s rejected without raising" % label, starts_with(e, "T00"), e)
    # T01 shape of task.json
    bad("T01", "unknown task.json field", A, lambda d: tj(d, extra=1))
    bad("T01", "missing task.json field", A, lambda d: tj(d, title=KeyError))
    for label, text in (("null", "null"), ("list", "[1]"), ("string", '"x"'), ("number", "5")):
        bad("T01", "task.json is %s" % label, A, lambda d, t=text: write(d, "task.json", t))
    bad("T01", "task.json is null (driver package)", D, lambda d: write(d, "task.json", "null"))
    bad("T02", "schema_version 0.2", A, lambda d: tj(d, schema_version="0.2"))
    bad("T02", "schema_version as number", A, lambda d: tj(d, schema_version=0.1))
    ok("T02", "schema_version the string 0.1", A, lambda d: tj(d, schema_version="0.1"))
    # T03: the directory is renamed with the task_id (when it is a string), so only the format is wrong
    for label, v in (("uppercase", "Ans-Upper"), ("too short", "ab"), ("49 characters", "a" * 49), ("number", 123),
                     ("list", ["x"]), ("null", None)):
        bad("T03", "task_id " + label, A, lambda d, v=v: tj(d, task_id=v), name=v if isinstance(v, str) else None)
    for label, v in (("3 characters", "abc"), ("48 characters", "a" * 48)):
        ok("T03", "task_id " + label, A, lambda d, v=v: tj(d, task_id=v), name=v)
    bad("T04", "directory name differs from task_id", A, lambda d: None, name="ans-other-dir")
    bad("T04", "task_id differs from directory name", A, lambda d: tj(d, task_id="other-task"))
    for label, v in (("zero", 0), ("bool", True), ("float", 1.5), ("string", "1")):
        bad("T05", "version " + label, A, lambda d, v=v: tj(d, version=v))
    ok("T05", "version 2", A, lambda d: tj(d, version=2))
    for label, v in (("unknown", "astrology"), ("list", ["math"]), ("null", None)):
        bad("T06", "dimension " + label, A, lambda d, v=v: tj(d, dimension=v))
    for dim in R.DIMENSIONS:
        ok("T06", "dimension " + dim, A, lambda d, dim=dim: tj(d, dimension=dim))
    bad("T07", "check_type other", A, lambda d: tj(d, check_type="manual"))
    bad("T08", "empty title", A, lambda d: tj(d, title=""))
    bad("T08", "title of 201 characters", A, lambda d: tj(d, title="x" * 201))
    ok("T08", "title of 200 characters", A, lambda d: tj(d, title="x" * 200))
    # T09: required paths
    bad("T09", "missing task.json", A, lambda d: rm(d, "task.json"))
    bad("T09", "missing prompt.md", A, lambda d: rm(d, "prompt.md"))
    bad("T09", "missing input/", A, lambda d: rm(d, "input"))
    bad("T09", "input is a file, not a directory", A, lambda d: (rm(d, "input"), write(d, "input", "x")))
    bad("T09", "prompt.md is a directory", A, lambda d: (rm(d, "prompt.md"), os.mkdir(os.path.join(d, "prompt.md"))))
    bad("T09", "missing check/expected.json (answer package)", A, lambda d: rm(d, "check/expected.json"))
    bad("T09", "missing check/expected.json (driver package)", D, lambda d: rm(d, "check/expected.json"))
    # T10: driver paths and non-empty directories
    bad("T10", "missing driver.py", D, lambda d: rm(d, "check/driver.py"))
    bad("T10", "driver.py is a directory", D, lambda d: (rm(d, "check/driver.py"), os.mkdir(os.path.join(d, "check", "driver.py"))))
    bad("T10", "missing cases.json", D, lambda d: rm(d, "check/cases.json"))
    bad("T10", "missing check/ref", D, lambda d: rm(d, "check/ref"))
    bad("T10", "missing check/wrong", D, lambda d: rm(d, "check/wrong"))
    bad("T10", "empty check/ref", D, lambda d: rm(d, "check/ref/solution.py"))
    bad("T10", "empty check/wrong", D, lambda d: rm(d, "check/wrong/solution.py"))
    bad("T10", "check/ref holds only an empty subdirectory", D,
        lambda d: (rm(d, "check/ref/solution.py"), os.mkdir(os.path.join(d, "check", "ref", "sub"))))
    ok("T10", "check/ref with a file in a subdirectory", D,
       lambda d: (os.mkdir(os.path.join(d, "check", "ref", "sub")),
                  os.replace(os.path.join(d, "check", "ref", "solution.py"), os.path.join(d, "check", "ref", "sub", "solution.py"))))
    bad("T11", "answer package without wrong_answer.json", A, lambda d: rm(d, "check/wrong_answer.json"))
    # T12 / T13: top-level shape
    for label, text in (("not an object", "[1]"), ("null", "null"), ("string", '"x"'), ("extra key", '{"results":[1],"x":1}'),
                        ("empty list", '{"results":[]}'), ("results not a list", '{"results":1}'),
                        ("answer key instead", '{"answer":1}'), ("empty object", "{}")):
        bad("T12", "driver expected.json " + label, D, lambda d, t=text: write(d, "check/expected.json", t))
    for label, text in (("not an object", "5"), ("null", "null"), ("list", "[]"), ("extra key", '{"answer":3,"x":1}'),
                        ("answer null", '{"answer":null}'), ("results key instead", '{"results":[3]}'), ("empty object", "{}")):
        bad("T12", "answer expected.json " + label, A, lambda d, t=text: write(d, "check/expected.json", t))
    for label, text in (("not an object", '"x"'), ("null", "null"), ("list", "[]"), ("extra key", '{"answer":4,"x":1}'),
                        ("answer null", '{"answer":null}'), ("empty object", "{}")):
        bad("T13", "wrong_answer.json " + label, A, lambda d, t=text: write(d, "check/wrong_answer.json", t))
    ok("T12", "driver expected.json with a non-empty results list", D, lambda d: write(d, "check/expected.json", '{"results":[1,2]}'))
    ok("T13", "wrong_answer.json with a falsy but non-null answer", A, lambda d: write(d, "check/wrong_answer.json", '{"answer":0}'))
    bad("T14", "wrong answer equals expected (different bytes)", A,
        lambda d: write(d, "check/wrong_answer.json", '{ "answer" : { "vowels" : 3 } }'))
    bad("T14", "wrong answer equals expected (key order)", A,
        lambda d: (write(d, "check/expected.json", '{"answer":{"a":1,"b":2}}'), write(d, "check/wrong_answer.json", '{"answer":{"b":2,"a":1}}')))
    # T15: strict JSON inside the package. Duplicate keys are written as raw bytes (a real duplicate, not trailing garbage).
    def dup_first_key(d, rel, key, val):
        raw = read(d, rel)
        assert raw.lstrip().startswith(b"{")
        write(d, rel, raw.replace(b"{", b'{"%s":%s,' % (key, val), 1))
    bad("T15", "duplicate key in task.json", A, lambda d: dup_first_key(d, "task.json", b"title", b'"dup"'))
    bad("T15", "duplicate key in task.json (driver package)", D, lambda d: dup_first_key(d, "task.json", b"version", b"1"))
    bad("T15", "duplicate key in expected.json", A, lambda d: write(d, "check/expected.json", b'{"answer":1,"answer":2}'))
    bad("T15", "duplicate key in wrong_answer.json", A, lambda d: write(d, "check/wrong_answer.json", b'{"answer":1,"answer":2}'))
    bad("T15", "duplicate key in cases.json", D, lambda d: write(d, "check/cases.json", b'{"a":1,"a":2}'))
    bad("T15", "NaN in expected.json", A, lambda d: write(d, "check/expected.json", '{"answer":NaN}'))
    bad("T15", "Infinity in wrong_answer.json", A, lambda d: write(d, "check/wrong_answer.json", '{"answer":Infinity}'))
    bad("T15", "exponent overflow 1e999 in expected.json", A, lambda d: write(d, "check/expected.json", '{"answer":1e999}'))
    bad("T15", "exponent overflow -1e999 in task.json", A, lambda d: write(d, "task.json", '{"version":-1e999}'))
    bad("T15", "invalid JSON in cases.json", D, lambda d: write(d, "check/cases.json", "{nope"))
    bad("T15", "empty task.json", A, lambda d: write(d, "task.json", b""))
    bad("T15", "not UTF-8 in expected.json", A, lambda d: write(d, "check/expected.json", b"\xff\xfe"))
    bad("T15", "nesting too deep in expected.json", A, lambda d: write(d, "check/expected.json", b"[" * 100000 + b"]" * 100000))
    ok("T15", "finite float in cases.json", D, lambda d: write(d, "check/cases.json", '{"a":1.5e300}'))
    shutil.rmtree(TMP_ROOT, ignore_errors=True)

# ------------------------------------------------------------------ part 2b: run records
GOOD = {"run_id": "run-0001", "task_key": "claude:drv-sum-list", "task_id": "drv-sum-list", "task_version": 1,
        "dimension": "engineering", "author_family": "anthropic", "adapter": "claude", "repeat": 0, "track": "S-A",
        "dataset_split": "development", "attempt_id": "p-000001", "outcome": "exited_ok", "failure_category": None,
        "claim": "completed", "claim_status": "valid", "verification": "pass", "duration_s": 120,
        "contamination": {"training_data": "unknown", "task_exposure": "not_detected(relay-isolation)",
                          "same_family_style": "detected(author_family=anthropic)", "cross_session_memory": "n/a"}}
CODEX = dict(GOOD, run_id="run-0002", task_key="codex:ans-gcd-pair", task_id="ans-gcd-pair", dimension="math",
             author_family="openai", adapter="codex", track="S-B", attempt_id="p-000002")
SHA = "sha256:" + "ab" * 32

def mutate(base=GOOD, **kw):
    r = copy.deepcopy(base)
    for k, v in kw.items():
        if v is KeyError:
            del r[k]
        else:
            r[k] = v
    return r

def cont(**kw):
    c = dict(GOOD["contamination"]); c.update(kw)
    return mutate(contamination=c)

def rej(rid, label, rec):
    e = R.validate_run_record(rec)
    check("%s rejects %s" % (rid, label), starts_with(e, rid), e)

def records_tests():
    check("R01 valid claude/S-A record accepted", R.validate_run_record(GOOD) == [], R.validate_run_record(GOOD))
    check("R08 valid codex/S-B record accepted", R.validate_run_record(CODEX) == [], R.validate_run_record(CODEX))
    for k in R.RECORD_REQUIRED:
        rej("R01", "missing " + k, mutate(**{k: KeyError}))
    rej("R01", "unknown field", mutate(extra=1))
    rej("R01", "non-object record", [1])
    check("R19 all optional fields accepted",
          R.validate_run_record(mutate(exposure_status="unexposed", reference_solution_hash=SHA, evaluator_version="1")) == [])
    check("R19 reference_solution_hash alone accepted", R.validate_run_record(mutate(reference_solution_hash=SHA)) == [])
    for label, v in (("no prefix", "ab" * 32), ("short", "sha256:ab"), ("uppercase", "sha256:" + "AB" * 32), ("number", 5), ("empty", "")):
        rej("R19", "reference_solution_hash " + label, mutate(reference_solution_hash=v))
    rej("R19", "empty exposure_status", mutate(exposure_status=""))
    rej("R19", "empty evaluator_version", mutate(evaluator_version=""))
    for k in ("exposure_status", "evaluator_version"):
        check("R19 %s of 200 characters accepted" % k, R.validate_run_record(mutate(**{k: "x" * 200})) == [])
        rej("R19", "%s of 201 characters" % k, mutate(**{k: "x" * 201}))
    for label, v in (("empty", ""), ("leading dot", ".x"), ("space", "a b"), ("too long", "a" * 65), ("number", 1), ("list", ["a"])):
        rej("R02", "run_id " + label, mutate(run_id=v))
    check("R03 unique run_ids accepted", R.validate_run_log([GOOD, mutate(run_id="run-0009", repeat=1)]) == [])
    e = R.validate_run_log([GOOD, mutate(repeat=1)])
    check("R03 duplicate run_id rejected", starts_with(e, "R03"), e)
    e = R.validate_run_log([GOOD, mutate(run_id="run-0009", dimension="x")])
    check("R03 invalid record inside a log rejected (error keeps the record's rule id first)",
          starts_with(e, "R07") and "record 1" in e[0], e)
    e = R.validate_run_log({"a": 1})
    check("R03 non-list log rejected", starts_with(e, "R03"), e)
    rej("R04", "task_key prefix not an adapter", mutate(task_key="gemini:drv-sum-list"))
    rej("R04", "task_key without prefix", mutate(task_key="drv-sum-list"))
    rej("R04", "task_key suffix differs from task_id", mutate(task_key="claude:other-task"))
    rej("R04", "task_id bad format", mutate(task_id="X", task_key="claude:X"))
    rej("R05", "author_family differs from key prefix", mutate(author_family="openai"))
    rej("R05", "author_family unknown family", mutate(task_key="codex:drv-sum-list", author_family="anthropic"))
    for label, v in (("zero", 0), ("bool", True), ("float", 1.5), ("string", "1")):
        rej("R06", "task_version " + label, mutate(task_version=v))
    rej("R07", "unknown dimension", mutate(dimension="astrology"))
    rej("R08", "unknown adapter", mutate(adapter="gemini"))
    rej("R09", "negative repeat", mutate(repeat=-1))
    rej("R09", "bool repeat", mutate(repeat=False))
    rej("R10", "S-B for claude", mutate(track="S-B"))
    rej("R10", "S-A for codex", mutate(CODEX, track="S-A"))
    rej("R10", "track C (reserved for E01)", mutate(track="C"))
    rej("R10", "track C with codex", mutate(CODEX, track="C"))
    rej("R11", "dataset_split test", mutate(dataset_split="test"))
    rej("R12", "empty attempt_id", mutate(attempt_id=""))
    rej("R13", "unknown outcome", mutate(outcome="done"))
    check("R13 outcome null accepted", R.validate_run_record(mutate(outcome=None)) == [])
    rej("R14", "unknown failure_category", mutate(failure_category="oops"))
    check("R14 infra_crash accepted (spec §5.4)", R.validate_run_record(mutate(failure_category="infra_crash")) == [])
    rej("R15", "unknown claim", mutate(claim="maybe"))
    rej("R16", "unknown claim_status", mutate(claim_status="maybe"))
    rej("R17", "unknown verification", mutate(verification="ok"))
    for label, v in (("negative", -1), ("float", 1.5), ("bool", True), ("string", "1")):
        rej("R18", "duration_s " + label, mutate(duration_s=v))
    c = dict(GOOD["contamination"]); del c["training_data"]
    rej("R20", "contamination missing a field", mutate(contamination=c))
    c = dict(GOOD["contamination"]); c["extra"] = "unknown"
    rej("R20", "contamination unknown field", mutate(contamination=c))
    rej("R20", "contamination not an object", mutate(contamination=[]))
    for v in ("unknown", "n/a", "not_detected(relay-isolation)", "detected(author_family=openai)"):
        check("R21 accepts %s" % v, R.validate_run_record(cont(task_exposure=v)) == [])
    for v in ("none", "not_detected", "not_detected()", "detected", "absent(x)", "see G0 C06", "", None, "Unknown", 1, ["unknown"]):
        rej("R21", "contamination value %r" % (v,), cont(cross_session_memory=v))

# ------------------------------------------------------------------ part 2c: frozen Development Set
def load_devset_fixture():
    raw = open(os.path.join(BENCH, "devset-rc5-shape.json"), "rb").read()
    sha = open(os.path.join(BENCH, "devset-rc5-shape.sha256")).read().strip()
    return raw, R.loads_strict(raw), sha

def seal(obj):
    return hashlib.sha256(R.devset_bytes(obj)).hexdigest()

NOSHA = object()

def devset_tests():
    raw, d0, sha0 = load_devset_fixture()
    check("D17 rc5-shaped fixture is byte-identical to the relay serialization", R.devset_bytes(d0) == raw)
    check("D17 rc5-shaped fixture (float frozen_at) accepted", R.validate_devset(d0, sha0) == [], R.validate_devset(d0, sha0))
    check("D17 fixture sha256 file matches the raw bytes", hashlib.sha256(raw).hexdigest() == sha0)
    check("D17 fixture has float frozen_at, both adapters and both check types",
          isinstance(d0["frozen_at"], float) and {k.split(":")[0] for k in d0["tasks"]} == {"claude", "codex"}
          and {v["task"]["check_type"] for v in d0["tasks"].values()} == {"driver", "answer"})
    def ok(label, rid, mut):
        d = copy.deepcopy(d0); mut(d)
        e = R.validate_devset(d, seal(d))
        check("%s %s accepted" % (rid, label), e == [], e)
    def bad(rid, label, mut, sha=NOSHA):
        d = copy.deepcopy(d0); mut(d)
        e = R.validate_devset(d, seal(d) if sha is NOSHA else sha)
        check("%s rejects %s" % (rid, label), starts_with(e, rid), e)
    first = sorted(d0["tasks"])[0]
    drv = next(k for k, v in sorted(d0["tasks"].items()) if v["task"]["check_type"] == "driver")
    ans = next(k for k, v in sorted(d0["tasks"].items()) if v["task"]["check_type"] == "answer")
    for k in R.DEVSET_KEYS:
        bad("D01", "missing " + k, lambda d, k=k: d.pop(k))
    bad("D01", "unknown top-level field", lambda d: d.update(extra=1))
    bad("D02", "frozen false", lambda d: d.update(frozen=False))
    bad("D02", "frozen as 1", lambda d: d.update(frozen=1))
    ok("integer frozen_at", "D03", lambda d: d.update(frozen_at=1765123456))
    ok("string frozen_at", "D03", lambda d: d.update(frozen_at="2026-12-07T00:00:00Z"))
    for label, v in (("bool", True), ("NaN", float("nan")), ("Infinity", float("inf")), ("-Infinity", float("-inf")),
                     ("empty string", ""), ("list", [1]), ("null", None), ("dict", {})):
        bad("D03", "frozen_at " + label, lambda d, v=v: d.update(frozen_at=v))
    for label, v in (("zero", 0), ("bool", True), ("float", 6.0), ("string", "6"), ("null", None)):
        bad("D04", "minimum_target " + label, lambda d, v=v: d.update(minimum_target=v))
    bad("D05", "meets_minimum false while len >= minimum", lambda d: d.update(meets_minimum=False))
    bad("D05", "meets_minimum true while len < minimum", lambda d: d.update(minimum_target=7))
    bad("D05", "meets_minimum not a bool", lambda d: d.update(meets_minimum=1))
    ok("minimum_target above task count with meets_minimum false", "D05", lambda d: d.update(minimum_target=7, meets_minimum=False))
    bad("D06", "empty tasks", lambda d: d.update(tasks={}, meets_minimum=False))
    bad("D06", "tasks as list", lambda d: d.update(tasks=[], meets_minimum=False))
    for label, newkey in (("no prefix", "drv-new-task"), ("unknown author", "gemini:drv-new-task"), ("bad task_id", "claude:X"),
                          ("empty", ""), ("upper-case prefix", "Claude:drv-new-task")):
        def mut(d, newkey=newkey):
            d["tasks"][newkey] = d["tasks"].pop(first)
        bad("D07", "task key " + label, mut)
    for k in R.DEVSET_TASK_KEYS:
        bad("D08", "entry missing " + k, lambda d, k=k: d["tasks"][first].pop(k))
    bad("D08", "entry unknown field", lambda d: d["tasks"][first].update(extra=1))
    bad("D08", "entry not an object", lambda d: d["tasks"].update({first: []}))
    bad("D09", "author_family differs from key prefix", lambda d: d["tasks"][first].update(author_family="openai"))
    bad("D09", "author_family arbitrary", lambda d: d["tasks"][first].update(author_family="x"))
    for label, v in (("not prefixed", "ab" * 32), ("short", "sha256:ab"), ("number", 1), ("empty", ""), ("null", None)):
        bad("D10", "source " + label, lambda d, v=v: d["tasks"][first].update(source=v))
    bad("D11", "valid false", lambda d: d["tasks"][first].update(valid=False))
    bad("D11", "valid as 1", lambda d: d["tasks"][first].update(valid=1))
    bad("D12", "non-empty errors", lambda d: d["tasks"][first].update(errors=["missing prompt.md"]))
    bad("D12", "errors null", lambda d: d["tasks"][first].update(errors=None))
    bad("D12", "errors as string", lambda d: d["tasks"][first].update(errors=""))
    bad("D13", "driver self_test: wrong did not fail", lambda d: d["tasks"][drv]["self_test"].update(wrong="pass"))
    bad("D13", "driver self_test: ref did not pass", lambda d: d["tasks"][drv]["self_test"].update(ref="fail"))
    bad("D13", "driver self_test: ref inconclusive", lambda d: d["tasks"][drv]["self_test"].update(ref="inconclusive"))
    bad("D13", "answer self_test: ok false", lambda d: d["tasks"][ans]["self_test"].update(ok=False))
    bad("D13", "answer self_test: ok as 1", lambda d: d["tasks"][ans]["self_test"].update(ok=1))
    bad("D13", "answer self_test: wrong not distinguishable", lambda d: d["tasks"][ans]["self_test"].update(wrong_judges="not_distinguishable"))
    bad("D13", "answer self_test: expected_judges invalid", lambda d: d["tasks"][ans]["self_test"].update(expected_judges="invalid"))
    bad("D13", "self_test unknown field", lambda d: d["tasks"][drv]["self_test"].update(extra="pass"))
    bad("D13", "self_test missing field", lambda d: d["tasks"][drv]["self_test"].pop("wrong"))
    bad("D13", "self_test with the other check type's shape",
        lambda d: d["tasks"][drv].update(self_test=copy.deepcopy(d["tasks"][ans]["self_test"])))
    bad("D13", "self_test null", lambda d: d["tasks"][drv].update(self_test=None))
    bad("D14", "task with a bad dimension", lambda d: d["tasks"][first]["task"].update(dimension="astrology"))
    bad("D14", "task with an unknown field", lambda d: d["tasks"][first]["task"].update(extra=1))
    bad("D14", "task_id differs from the key suffix", lambda d: d["tasks"][first]["task"].update(task_id="other-task"))
    bad("D14", "task not an object", lambda d: d["tasks"][first].update(task=[]))
    for label, v in (("uppercase", "A" * 64), ("short", "ab"), ("empty", ""), ("null", None), ("number", 1), ("0x prefix", "0x" + "a" * 62)):
        bad("D15", "sha256 " + label, lambda d: None, sha=v)
    bad("D16", "content changed after freezing (title)", lambda d: d["tasks"][first]["task"].update(title="changed"), sha=sha0)
    def add_task(d):
        # a complete, valid new entry (key, author_family and task_id all consistent): only the hash can reject it
        entry = copy.deepcopy(d["tasks"][first])
        entry["task"]["task_id"] = "added-task"
        d["tasks"][first.split(":")[0] + ":added-task"] = entry
    dd = copy.deepcopy(d0); add_task(dd)
    check("D16 the added-task variant is valid under its own hash", R.validate_devset(dd, seal(dd)) == [], R.validate_devset(dd, seal(dd)))
    bad("D16", "task added after freezing (only the hash rule fires)", add_task, sha=sha0)
    bad("D16", "wrong but well-formed sha256", lambda d: None, sha="0" * 64)

# ------------------------------------------------------------------ part 2d: strict JSON and never-raise fuzzing
BAD = [[], {}, None, True, False, 1.5, "x", "", -1, [[]], {"a": 1}, float("nan"), float("inf"), float("-inf")]

def same(a, b):
    return type(a) is type(b) and (a == b or (isinstance(a, float) and math.isnan(a) and math.isnan(b)))

def fuzz(name, base, validate, paths, rule_of, skip=None):
    """Replace one field at a time with wrong-typed values. The validator must not raise, must return a
    non-empty error list, and every error must start with a rule id from rule_of(path) (a set of ids)."""
    skip = skip or {}
    for path in paths:
        rules = rule_of(path)
        problems = []
        for v in BAD:
            if any(same(v, s) for s in skip.get(path, ())):
                continue
            obj = copy.deepcopy(base)
            cur = obj
            for p in path[:-1]:
                cur = cur[p]
            cur[path[-1]] = v
            try:
                e = validate(obj)
            except Exception as ex:  # noqa: BLE001
                problems.append("%r raised %s" % (v, type(ex).__name__))
                continue
            if not (isinstance(e, list) and e and all(any(x.startswith(r + ": ") for r in rules) for x in e)):
                problems.append("%r -> %r" % (v, e))
        check("X03 fuzz %s.%s expects only %s" % (name, ".".join(map(str, path)), "/".join(sorted(rules))), not problems, problems)

def loads_rejects(data):
    try:
        R.loads_strict(data)
        return "accepted"
    except ValueError:
        return "rejected"

def strict_tests():
    loads = R.loads_strict
    check("X01 loads_strict accepts plain JSON (bytes)", loads(b'{"a":[1,2.5,null]}') == {"a": [1, 2.5, None]})
    check("X01 loads_strict accepts plain JSON (str)", loads('{"a":1}') == {"a": 1})
    for label, data in (("duplicate key", b'{"a":1,"a":2}'), ("nested duplicate key", b'{"x":{"a":1,"a":1}}'),
                        ("duplicate key in list item", b'[{"a":1,"a":2}]')):
        got = loads_rejects(data)
        check("X01 loads_strict rejects %s" % label, got == "rejected", got)
    for label, data in (("NaN", b'{"a":NaN}'), ("Infinity", b'{"a":Infinity}'), ("-Infinity", b'{"a":-Infinity}'),
                        ("nested NaN", b'[[{"a":NaN}]]'), ("invalid UTF-8", b'\xff\xfe'), ("trailing garbage", b'{"a":1} x'),
                        ("exponent overflow 1e999", b'{"a":1e999}'), ("exponent overflow -1e999", b'[-1e999]'),
                        ("exponent overflow 1E+400", b'1E+400'), ("overflow with fraction 1.5e999", b'{"a":[1.5e999]}'),
                        ("nesting too deep", b"[" * 100000 + b"]" * 100000)):
        got = loads_rejects(data)
        check("X02 loads_strict rejects %s" % label, got == "rejected", got)
    check("X02 loads_strict accepts large but finite floats", loads(b'[1e300,-1.5e-300,0.0,1e-999]') == [1e300, -1.5e-300, 0.0, 0.0])
    big = b"1" + b"0" * 400
    check("X02 loads_strict leaves integers alone (400-digit integer)", loads(big) == int(big))
    # whole-input fuzz: any JSON value as the object under validation; errors carry the validator's top-level rule
    for name, fn, rule in (("run_record", R.validate_run_record, "R01"), ("run_log", R.validate_run_log, "R03"),
                           ("task_json", R.validate_task_json, "T01"), ("devset", lambda v: R.validate_devset(v, "0" * 64), "D01"),
                           ("contamination", R.validate_contamination, "R20")):
        outs = []
        for v in BAD + [{"x": [1]}, "{}"]:
            try:
                e = fn(v)
                if name == "run_log" and v == []:
                    if e != []:
                        outs.append("%r -> %r" % (v, e))
                elif not starts_with(e, rule) and not (name == "run_log" and starts_with(e, "R01")):
                    outs.append("%r -> %r" % (v, e))
            except Exception as ex:  # noqa: BLE001
                outs.append("%r raised %s" % (v, type(ex).__name__))
        check("X03 fuzz %s: any JSON value as the whole input expects only %s" % (name, rule), not outs, outs)
    # Non-string keys cannot come from JSON (the contract says external input is standard JSON); this is a
    # defensive check that must still return X03 errors and never raise, at any depth.
    _raw, d0, _sha = load_devset_fixture()
    first = sorted(d0["tasks"])[0]
    def deep(mut):
        d = copy.deepcopy(d0); mut(d); return d
    nested_run = mutate(contamination=dict(GOOD["contamination"], **{"x": "unknown"}))
    nested_run["contamination"][1] = "unknown"
    cases = [("run_record", R.validate_run_record, {1: "a", None: "b", "x": 1}),
             ("run_record nested in contamination", R.validate_run_record, nested_run),
             ("run_log (record with a non-string key)", R.validate_run_log, [GOOD, {1: "a"}]),
             ("contamination", R.validate_contamination, {1: "a"}),
             ("task_json", R.validate_task_json, {1: "a", None: "b", "x": 1}),
             ("devset top level", lambda v: R.validate_devset(v, "0" * 64), {1: "a", None: "b"}),
             ("devset tasks keys", lambda v: R.validate_devset(v, "0" * 64), deep(lambda d: d["tasks"].update({5: d["tasks"][first]}))),
             ("devset entry", lambda v: R.validate_devset(v, "0" * 64), deep(lambda d: d["tasks"][first].update({7: "x"}))),
             ("devset nested task", lambda v: R.validate_devset(v, "0" * 64), deep(lambda d: d["tasks"][first]["task"].update({None: "x"}))),
             ("devset nested self_test", lambda v: R.validate_devset(v, "0" * 64), deep(lambda d: d["tasks"][first]["self_test"].update({2: "x"})))]
    for name, fn, v in cases:
        try:
            e = fn(v)
        except Exception as ex:  # noqa: BLE001
            e = "raised %s: %s" % (type(ex).__name__, ex)
        check("X03 non-string keys: %s returns X03 errors" % name, starts_with(e, "X03"), e)
    # field-by-field fuzz
    RR = {"run_id": "R02", "task_key": "R04", "task_id": "R04", "task_version": "R06", "dimension": "R07",
          "author_family": "R05", "adapter": "R08", "repeat": "R09", "track": "R10", "dataset_split": "R11",
          "attempt_id": "R12", "outcome": "R13", "failure_category": "R14", "claim": "R15", "claim_status": "R16",
          "verification": "R17", "duration_s": "R18"}
    fuzz("run_record", GOOD, R.validate_run_record, [(k,) for k in RR], lambda p: {RR[p[0]]},
         skip={("run_id",): ["x"], ("attempt_id",): ["x"], ("outcome",): [None], ("failure_category",): [None],
               ("claim",): [None], ("claim_status",): [None]})
    fuzz("run_record", GOOD, R.validate_run_record, [("contamination",)], lambda p: {"R20"})
    fuzz("run_record", GOOD, R.validate_run_record, [("contamination", k) for k in R.CONTAMINATION_KEYS], lambda p: {"R21"})
    for k in R.RECORD_OPTIONAL:
        base = dict(GOOD, **{k: SHA if k == "reference_solution_hash" else "v1"})
        fuzz("run_record", base, R.validate_run_record, [(k,)], lambda p: {"R19"},
             skip={(k,): ["x"]} if k != "reference_solution_hash" else None)
    TT = {"schema_version": "T02", "task_id": "T03", "version": "T05", "dimension": "T06", "check_type": "T07", "title": "T08"}
    fuzz("task_json", {"schema_version": "0.1", "task_id": "drv-sum-list", "version": 1, "dimension": "math",
                       "check_type": "driver", "title": "t"}, R.validate_task_json,
         [(k,) for k in R.TASK_KEYS], lambda p: {TT[p[0]]}, skip={("title",): ["x"]})
    drv = next(k for k, v in sorted(d0["tasks"].items()) if v["task"]["check_type"] == "driver")
    ans = next(k for k, v in sorted(d0["tasks"].items()) if v["task"]["check_type"] == "answer")
    # devset fuzz uses the correct hash of each mutated document, so the hash rules (D15/D16) cannot fire and
    # the rule that rejects the mutation must be the one that owns the mutated field
    dv = lambda d: R.validate_devset(d, seal(d))
    DT = {"frozen": {"D02"}, "frozen_at": {"D03"}, "minimum_target": {"D04"}, "meets_minimum": {"D05"},
          "tasks": {"D05", "D06", "D07", "D08"}}
    fuzz("devset", d0, dv, [(k,) for k in DT], lambda p: DT[p[0]],
         skip={("frozen",): [True], ("frozen_at",): ["x", 1.5, -1], ("meets_minimum",): [True]})
    DE = {"author_family": "D09", "source": "D10", "valid": "D11", "errors": "D12", "self_test": "D13", "task": "D14"}
    fuzz("devset.entry", d0, dv, [("tasks", drv, k) for k in DE], lambda p: {DE[p[2]]}, skip={("tasks", drv, "valid"): [True], ("tasks", drv, "errors"): [[]]})
    fuzz("devset.task", d0, dv, [("tasks", drv, "task", k) for k in R.TASK_KEYS], lambda p: {"D14"},
         skip={("tasks", drv, "task", "title"): ["x"]})
    fuzz("devset.self_test.driver", d0, dv, [("tasks", drv, "self_test", k) for k in ("ref", "wrong")], lambda p: {"D13"})
    fuzz("devset.self_test.answer", d0, dv, [("tasks", ans, "self_test", k) for k in ("ok", "expected_judges", "wrong_judges")],
         lambda p: {"D13"}, skip={("tasks", ans, "self_test", "ok"): [True]})

# ------------------------------------------------------------------ the contract's rule-to-test table must match
def table_matches_tests():
    text = open(CONTRACT, encoding="utf-8").read()
    rows = re.findall(r"^\| ([TDRX][0-9]{2}) \|(.*)$", text, re.M)
    ids = [r[0] for r in rows]
    check("X05 contract table lists every rule exactly once", len(ids) == len(set(ids)) and len(ids) >= 60, len(ids))
    missing = []
    for rid, rest in rows:
        deferred = "归 B03" in rest or "归 I04" in rest
        covered = any(n.startswith(rid + " ") for n in NAMES)
        if not deferred and not covered:
            missing.append(rid)
    check("X05 every rule not deferred to B03/I04 has at least one test", not missing, missing)
    test_ids = {n.split(" ", 1)[0] for n in NAMES if re.match(r"[TDRX][0-9]{2} ", n)}
    check("X05 every test rule id is listed in the contract table", test_ids <= set(ids) | {"X05"}, sorted(test_ids - set(ids)))

if __name__ == "__main__":
    evaltool_tests()
    task_dir_tests()
    records_tests()
    devset_tests()
    strict_tests()
    table_matches_tests()
    print("FAILS", fails)
    sys.exit(1 if fails else 0)
