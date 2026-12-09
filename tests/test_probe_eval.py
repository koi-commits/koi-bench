"""R5-01 regression: required G0 probes must be strictly PASS."""
import os, runpy, sys
m = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "g0", "kb-probe"))
ev = m["evaluate"]
fails = 0
def check(name, got, want):
    global fails
    ok = got[0] == want
    print(("PASS " if ok else "FAIL ") + name + "  -> %s %s" % got)
    fails += not ok

# ChatGPT's reproduction (records without 'evidence', critical=False): only PASS may pass
for value, want in [("PASS", "PASS"), ("WARN", "FAIL"), ("BOGUS", "FAIL"), ("FAIL", "FAIL"), ("INCONCLUSIVE", "INCOMPLETE")]:
    check("required %s" % value, ev([{"id": "required", "result": value, "critical": False}], ["required"]), want)
check("required missing", ev([], ["required"]), "INCOMPLETE")
check("duplicate id", ev([{"id": "a", "result": "PASS"}, {"id": "a", "result": "PASS"}], ["a"]), "FAIL")
check("unknown field", ev([{"id": "a", "result": "PASS", "extra": 1}], ["a"]), "FAIL")
check("non-dict record", ev(["a"], []), "FAIL")
check("critical must be bool", ev([{"id": "a", "result": "PASS", "critical": "no"}], ["a"]), "FAIL")
check("allowlisted WARN (R01 degraded)", ev([{"id": "R01-systemd", "result": "WARN", "critical": False}], ["R01-systemd"]), "PASS")
check("non-required critical FAIL blocks", ev([{"id": "a", "result": "PASS"}, {"id": "B-x", "result": "FAIL", "critical": True}], ["a"]), "FAIL")
check("non-required info WARN ok", ev([{"id": "a", "result": "PASS"}, {"id": "N01-80", "result": "WARN", "critical": False}], ["a"]), "PASS")
check("non-required info FAIL ok (C08 handled by condition4)", ev([{"id": "a", "result": "PASS"}, {"id": "C08-x", "result": "FAIL", "critical": False}], ["a"]), "PASS")
# S01: non-string result values (unhashable or not) must fail closed without raising
for label, value in [("list", ["PASS"]), ("dict", {"PASS": 1}), ("None", None), ("int", 1)]:
    try:
        got = ev([{"id": "required", "result": value}], ["required"])
    except Exception as e:  # noqa: BLE001
        got = ("RAISED", type(e).__name__)
        fails += 1
        print("FAIL result is %s  -> raised %s" % (label, type(e).__name__))
        continue
    check("result is %s fails closed" % label, got, "FAIL")
    check("result is %s reports unknown_result" % label, ("FAIL" if "unknown_result:required" in got[1] else "?", got[1]), "FAIL")
print("FAILS", fails)
sys.exit(1 if fails else 0)
