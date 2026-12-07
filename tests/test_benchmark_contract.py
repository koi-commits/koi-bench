"""Offline tests for the benchmark task/record contract (docs/benchmark/contract.md).

Part 1 drives g0/lib/kb_evaltool.py (task-validate, answer-selftest) over tests/fixtures/tasks (Linux only).
Part 2 exercises benchmark/records.py (pure functions).
"""
import copy, hashlib, json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, ROOT)
from benchmark import records as R

TASKS = os.path.join(HERE, "fixtures", "tasks")
EVALTOOL = os.path.join(ROOT, "g0", "lib", "kb_evaltool.py")

fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)))
    fails += 0 if cond else 1

def evt(*args):
    env = dict(os.environ, KB_ALLOW_ROOT_FOR_TESTS="1")
    p = subprocess.run([sys.executable, EVALTOOL] + list(args), capture_output=True, env=env, timeout=60)
    return json.loads(p.stdout)

def evaltool_tests():
    for tid in ("drv-sum-list", "ans-count-vowels"):
        v = evt("task-validate", "--dir", os.path.join(TASKS, tid))
        check("task-validate accepts %s" % tid, v["ok"] is True and v["task"]["task_id"] == tid, v)
    for tid, why in (("bad-missing-file", "missing check/wrong_answer.json"), ("bad-dimension", "dimension"),
                     ("bad-unknown-field", "task.json keys"), ("bad-wrong-equals-expected", None)):
        v = evt("task-validate", "--dir", os.path.join(TASKS, tid))
        if why is None:      # structurally valid; must be rejected by the semantic self-test below
            check("task-validate passes structure of %s" % tid, v["ok"] is True, v)
        else:
            check("task-validate rejects %s" % tid, v["ok"] is False and any(why.split()[-1] in e for e in v["errors"]), v)
    d = os.path.join(TASKS, "ans-count-vowels", "check")
    st = evt("answer-selftest", "--expected", os.path.join(d, "expected.json"), "--wrong", os.path.join(d, "wrong_answer.json"))
    check("answer-selftest accepts distinct wrong answer", st["ok"] is True, st)
    d = os.path.join(TASKS, "bad-wrong-equals-expected", "check")
    raw_differ = open(os.path.join(d, "expected.json"), "rb").read() != open(os.path.join(d, "wrong_answer.json"), "rb").read()
    st = evt("answer-selftest", "--expected", os.path.join(d, "expected.json"), "--wrong", os.path.join(d, "wrong_answer.json"))
    check("answer-selftest rejects semantically equal wrong answer (bytes differ)", raw_differ and st["ok"] is False, st)

GOOD = {"run_id": "run-0001", "task_key": "claude:drv-sum-list", "task_id": "drv-sum-list", "task_version": 1,
        "dimension": "engineering", "author_family": "anthropic", "adapter": "claude", "repeat": 0, "track": "S-A",
        "dataset_split": "development", "attempt_id": "p-000001", "outcome": "exited_ok", "failure_category": None,
        "claim": "completed", "claim_status": "valid", "verification": "pass", "duration_s": 120,
        "contamination": {"training_data": "unknown", "task_exposure": "not_detected(relay-isolation)",
                          "same_family_style": "detected(author_family=anthropic)", "cross_session_memory": "n/a"}}

def mutate(**kw):
    r = copy.deepcopy(GOOD)
    for k, v in kw.items():
        if v is KeyError:
            del r[k]
        else:
            r[k] = v
    return r

def cont(**kw):
    c = dict(GOOD["contamination"])
    c.update(kw)
    return mutate(contamination=c)

def records_tests():
    check("run record: valid accepted", R.validate_run_record(GOOD) == [], R.validate_run_record(GOOD))
    check("run record: optional spec fields accepted",
          R.validate_run_record(mutate(exposure_status="unexposed", evaluator_version="1")) == [])
    bad = {"unknown field": mutate(extra=1), "missing run_id": mutate(run_id=KeyError),
           "bool as int": mutate(repeat=True), "float duration": mutate(duration_s=1.5),
           "bad dimension": mutate(dimension="astrology"), "bad split": mutate(dataset_split="test"),
           "track/adapter mismatch": mutate(track="S-B"), "bad failure_category": mutate(failure_category="oops"),
           "bad claim_status": mutate(claim_status="maybe"), "bad verification": mutate(verification="ok"),
           "task_key/task_id mismatch": mutate(task_key="claude:other-task"), "not an object": [1]}
    for name, rec in bad.items():
        check("run record: rejects " + name, R.validate_run_record(rec) != [])
    for v in ("unknown", "n/a", "not_detected(relay-isolation)", "detected(author_family=openai)"):
        check("contamination: accepts %s" % v, R.validate_run_record(cont(task_exposure=v)) == [])
    for v in ("none", "not_detected", "not_detected()", "detected", "absent(x)", "see G0 C06", "", None, "Unknown"):
        check("contamination: rejects %r" % (v,), R.validate_run_record(cont(cross_session_memory=v)) != [])
    c = dict(GOOD["contamination"]); del c["training_data"]
    check("contamination: rejects missing field", R.validate_run_record(mutate(contamination=c)) != [])
    c = dict(GOOD["contamination"]); c["extra"] = "unknown"
    check("contamination: rejects unknown field", R.validate_run_record(mutate(contamination=c)) != [])
    second = mutate(run_id="run-0002", repeat=1)
    check("run log: unique run_ids accepted", R.validate_run_log([GOOD, second]) == [])
    check("run log: duplicate run_id rejected", R.validate_run_log([GOOD, mutate(repeat=1)]) != [])

def devset():
    t = {"schema_version": "0.1", "task_id": "drv-sum-list", "version": 1, "dimension": "engineering",
         "check_type": "driver", "title": "Implement sum_list"}
    return {"frozen": True, "frozen_at": 1765000000, "minimum_target": 1, "meets_minimum": True,
            "tasks": {"claude:drv-sum-list": {"author_family": "anthropic", "source": "sha256:" + "0" * 64,
                                              "valid": True, "errors": None, "task": t,
                                              "self_test": {"ref": "pass", "wrong": "fail"}}}}

def devset_tests():
    d = devset()
    h = hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()
    check("devset: valid + matching sha256 accepted", R.validate_devset(d, h) == [], R.validate_devset(d, h))
    check("devset: wrong sha256 rejected", R.validate_devset(d, "0" * 64) != [])
    check("devset: malformed sha256 rejected", R.validate_devset(d, "ABC") != [])
    d2 = devset(); d2["tasks"]["claude:drv-sum-list"]["task"]["title"] = "changed"
    check("devset: content changed after freezing rejected", R.validate_devset(d2, h) != [])
    d2 = devset(); d2["extra"] = 1
    check("devset: unknown top-level field rejected", R.validate_devset(d2, h) != [])
    d2 = devset(); d2["frozen"] = False
    check("devset: not frozen rejected", R.validate_devset(d2, hashlib.sha256(R.devset_bytes(d2)).hexdigest()) != [])
    d2 = devset(); d2["tasks"]["claude:drv-sum-list"]["valid"] = False
    check("devset: task without passing self-test rejected", R.validate_devset(d2, hashlib.sha256(R.devset_bytes(d2)).hexdigest()) != [])
    d2 = devset(); d2["tasks"] = {}
    check("devset: empty rejected", R.validate_devset(d2, hashlib.sha256(R.devset_bytes(d2)).hexdigest()) != [])
    d2 = devset(); d2["tasks"]["claude:drv-sum-list"]["task"]["dimension"] = "astrology"
    check("devset: bad task dimension rejected", R.validate_devset(d2, hashlib.sha256(R.devset_bytes(d2)).hexdigest()) != [])
    d2 = devset(); d2["meets_minimum"] = False
    check("devset: inconsistent meets_minimum rejected", R.validate_devset(d2, hashlib.sha256(R.devset_bytes(d2)).hexdigest()) != [])

if __name__ == "__main__":
    evaltool_tests()
    records_tests()
    devset_tests()
    print("FAILS", fails)
    sys.exit(1 if fails else 0)
