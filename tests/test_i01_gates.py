"""I01: relay-gate and g1-gate (ADR-001 §6, §7), g1_report defect, effective deadline, relay public list. Pure Python."""
import hashlib, importlib.machinery, importlib.util, json, os, sys, tempfile
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ld = importlib.machinery.SourceFileLoader("kbrelay_i01", os.path.join(HERE, "..", "g0", "kb-relay"))
R = importlib.util.module_from_spec(importlib.util.spec_from_loader("kbrelay_i01", ld))
ld.exec_module(R)
fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  %s" % (detail,)))
    fails += not cond

tmp = tempfile.mkdtemp()
R.KB = os.path.join(tmp, "kb"); R.RELAY = os.path.join(R.KB, "relay"); R.EXPORT = os.path.join(R.KB, "export")
os.makedirs(R.RELAY); os.makedirs(os.path.join(R.KB, "reports")); os.makedirs(R.EXPORT)
R.log = lambda *a, **k: None

# ---------------------------------------------------------------- the rc5 defect (ADR-001 §6): reproduced first
# One passing scenario record, no S3 (orchestrator build) and no S5 (review) stage records: must NOT be G1_PASS.
H = "sha256:" + "a" * 64
defect_state = {"done": {"S1-S2": {"suite": H, "null_stub": {"public/scenarios/a.json": "fail"}},
                         "S4-r0": {"public/scenarios/a.json": {"verdict": "pass", "oracle": {"ok": True}}},
                         "S7": {"supervisor_probes_rc": 0, "e01": "VERIFIED"}}}
rep = R.g1_report(defect_state)
gate = json.load(open(os.path.join(R.KB, "reports", "g1-gate.json")))
check("g1_report with one passing scenario and no S3/S5 stage records is not G1_PASS (rc5 defect)", gate["status"] != "G1_PASS", gate)
check("the written gate file agrees with the returned report", rep["gate"]["status"] == gate["status"], (rep["gate"], gate))
print("FAILS", fails)
sys.exit(1 if fails else 0)
