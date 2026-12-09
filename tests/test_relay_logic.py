"""R5-03 / R5-04 / R5-05 and execution-time policy-hash checks, with the supervisor and evaluator mocked."""
import importlib.machinery, importlib.util, json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
ld = importlib.machinery.SourceFileLoader("kbrelay", os.path.join(HERE, "..", "g0", "kb-relay"))
R = importlib.util.module_from_spec(importlib.util.spec_from_loader("kbrelay", ld))
ld.exec_module(R)
fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  %s" % (detail,)))
    fails += not cond

tmp = tempfile.mkdtemp()
R.ATT = os.path.join(tmp, "att"); R.KB = os.path.join(tmp, "kb"); R.RELAY = os.path.join(R.KB, "relay")
os.makedirs(R.RELAY); os.makedirs(os.path.join(R.KB, "reports"))
ORIG_GATE = R.gate
R.gate = lambda *a, **k: None
R.log = lambda *a, **k: None
R.ework = lambda name: os.path.join(tmp, name)
R.give_to_eval = lambda src, name: src
R.cas_put = lambda repack, h: h
R.time.sleep = lambda s: None
R.shutil.chown = lambda *a, **k: None

def scenario(verdict, service_result, collect, inspect_ok=True, claim="valid"):
    def sup(*args, stdin_path=None):
        cmd = args[0]
        if cmd in ("prepare", "launch"):
            if cmd == "launch":
                d = os.path.join(R.ATT, args[1], "meta"); os.makedirs(d, exist_ok=True)
                open(os.path.join(d, "stdout.log"), "w").write("x"); open(os.path.join(d, "stderr.log"), "w").write("")
            return 0, {"ok": True}
        if cmd == "status":
            return 0, {"verdict": verdict, "clean": True, "stopped": {"service_result": service_result}}
        if cmd == "collect":
            return (0 if collect.get("status") == "ok" else 5), collect
        return 0, {}
    def evt(*args, stdin_path=None):
        if args[0] == "inspect":
            return {"ok": inspect_ok, "reasons": [] if inspect_ok else ["forbidden_paths"], "canary_hits": [], "dlp_hits": 0,
                    "claim_status": claim, "claim": {"claim": "completed"}, "canonical_hash": "sha256:" + "a" * 64,
                    "deliverable_names": ["kb.py"]}
        if args[0] == "classify":
            return {"category": None}
        raise AssertionError(args)
    R.sup, R.evt = sup, evt
    return R.run_attempt("t", "codex", "/dev/null", 10, "engineering")

ok_col = {"status": "ok", "bytes": 2048, "sha256": "x", "rejected_count": 0}
a = scenario("exited", "success", ok_col)
check("clean attempt is accepted", a.get("accepted_artifact") == "sha256:" + "a" * 64, a)
a = scenario("exited", "success", dict(ok_col, rejected_count=2))
check("R5-03 rejected entries -> invalid_output, not accepted",
      a.get("accepted_artifact") is None and a["failure_category"] == "invalid_output", a)
a = scenario("uncertain", None, ok_col)
check("R5-04 uncertain attempt -> evidence only, not accepted",
      a.get("accepted_artifact") is None and a.get("evidence_artifact") and a["failure_category"] == "uncertain", a)
a = scenario("exited", "exit-code", ok_col)
check("non-success exit -> not accepted", a.get("accepted_artifact") is None, a)
a = scenario("exited", "success", ok_col, claim="malformed")
check("malformed claim -> not accepted", a.get("accepted_artifact") is None, a)
a = scenario("exited", "success", ok_col, inspect_ok=False)
check("inspect failure -> not accepted, no evidence", a.get("accepted_artifact") is None and a.get("evidence_artifact") is None, a)

# R5-05 gates, as revised by I01 / ADR-001 §6 (G2 needs the relay conditions, not G1_PASS; the Pilot needs the relay-gate: see
# test_i01_gates.py for the full coverage)
try:
    R.g2(); check("g2 without the relay conditions refused", False)
except R.Stop as e:
    check("g2 without the relay conditions refused", "relay conditions" in str(e))
try:
    R.pilot(); check("pilot without frozen devset refused", False)
except R.Stop as e:
    check("pilot without frozen devset refused", "frozen" in str(e))
body = json.dumps({"frozen": True, "tasks": {"claude:t1": {"valid": True}}}, sort_keys=True).encode()
open(os.path.join(R.KB, "devset.json"), "wb").write(body + b" ")
import hashlib; open(os.path.join(R.KB, "devset.sha256"), "w").write(hashlib.sha256(body).hexdigest())
try:
    R.pilot(); check("tampered devset refused", False)
except R.Stop as e:
    check("tampered devset refused", "changed" in str(e))

# execution-time policy hash
R2 = R
R2.gate = ORIG_GATE
R2.KB = os.path.join(tmp, "kb2"); os.makedirs(os.path.join(R2.KB, "reports"))
json.dump({"status": "G0_PASS"}, open(os.path.join(R2.KB, "reports", "g0-status.json"), "w"))
auth = {"schema_version": "0.1", "tiers": {"engineering": True}, "disabled_providers": [], "approval": None}
ap = os.path.join(R2.KB, "authorization.json")
json.dump(auth, open(ap, "w"))
auth["approval"] = {"approved_by": "koi", "policy_hash": R2.compute_policy_hash(ap)}
json.dump(auth, open(ap, "w"))
R2.MIN_FREE_BYTES = 0
try:
    R2.gate("engineering"); check("approved policy passes gate", True)
except R2.Stop as e:
    check("approved policy passes gate", False, e)
auth["tiers"]["benchmark"] = True          # edited after approval
json.dump(auth, open(ap, "w"))
try:
    R2.gate("engineering"); check("policy edited after approval refused", False)
except R2.Stop as e:
    check("policy edited after approval refused", "policy_hash" in str(e))
open(os.path.join(R2.KB, "HALT"), "w").write("1")
try:
    R2.gate("engineering"); check("HALT refused", False)
except R2.Stop as e:
    check("HALT refused", "HALT" in str(e))
print("FAILS", fails)
sys.exit(1 if fails else 0)
