"""I01: relay-gate and g1-gate (ADR-001 §6, §7), g1_report defect, effective deadline, relay public list. Pure Python."""
import contextlib, hashlib, importlib.machinery, importlib.util, io, json, os, shutil, sys, tempfile, time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
RELAY_PATH = os.path.join(HERE, "..", "g0", "kb-relay")
ld = importlib.machinery.SourceFileLoader("kbrelay_i01", RELAY_PATH)
R = importlib.util.module_from_spec(importlib.util.spec_from_loader("kbrelay_i01", ld))
ld.exec_module(R)
fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  %s" % (detail,)))
    fails += not cond

R.log = lambda *a, **k: None
def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)
def sha(b): return hashlib.sha256(b).hexdigest()
def put(path, obj, raw=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(obj if raw else json.dumps(obj, sort_keys=True).encode())
def refused(fn, *a, **k):
    """The Stop message, or 'accepted'."""
    try:
        fn(*a, **k)
        return "accepted"
    except R.Stop as e:
        return str(e)

# ---------------------------------------------------------------- the lab: a complete, passing set of synthetic inputs
TCB_NAMES = ["kb-supervisor", "kb-relay", "kb-probe", "kb-evaltool", "kb_evaltool.py", "kb_scenario_exec.py", "SHA256SUMS", "managed-settings.json", "error-samples.json"]
class Lab:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="kb-i01-")
        R.KB = os.path.join(self.root, "kb"); R.RELAY = os.path.join(R.KB, "relay"); R.EXPORT = os.path.join(R.KB, "export")
        for d in (R.RELAY, R.EXPORT, os.path.join(R.KB, "reports")):
            os.makedirs(d)
        self.rep = os.path.join(R.KB, "reports")
        self.tcb = {n: os.path.join(self.root, "tcb", n) for n in TCB_NAMES}
        for n, p in self.tcb.items():
            put(p, ("content of %s\n" % n).encode(), raw=True)
        self.write_tcb_list()
        put(os.path.join(self.rep, "g0-status.json"), {"status": "G0_PASS", "reasons": [], "disabled_providers": [], "condition4": {"claude": "PASS", "codex": "PASS"}})
        ids = []
        for p in ("claude", "codex"):
            ids += [i for i in R.c01_c08_ids(p) if i not in ids]          # C07 is shared by both providers
        self.online = [{"id": i, "result": "PASS", "critical": True, "evidence": ""} for i in ids]
        put(os.path.join(self.rep, "g0-online.json"), self.online)
        self.auth = {"schema_version": "0.1", "tiers": {"engineering": True, "benchmark": True}, "disabled_providers": [], "approval": None}
        self.write_auth()
        self.devset = {"frozen": True, "tasks": {"claude:t1": {"valid": True}}}
        self.write_devset()
        self.write_evidence()
    def write_tcb_list(self):
        put(os.path.join(self.rep, "policy-hashes.txt"), "".join("%s  %s\n" % (sha(open(p, "rb").read()), p) for p in self.tcb.values()).encode(), raw=True)
    def write_auth(self):
        a = dict(self.auth, approval=None)
        put(os.path.join(R.KB, "authorization.json"), a)
        a["approval"] = {"approved_by": "koi", "policy_hash": R.compute_policy_hash(os.path.join(R.KB, "authorization.json"))}
        put(os.path.join(R.KB, "authorization.json"), a)
    def write_devset(self):
        body = json.dumps(self.devset, sort_keys=True).encode()
        put(os.path.join(R.KB, "devset.json"), body, raw=True)
        put(os.path.join(R.KB, "devset.sha256"), sha(body).encode(), raw=True)
    def digest(self):
        return R.tcb_digest(R.tcb_snapshot()[0])
    def evidence(self, status="PASS", digest=None, **extra):
        return dict({"schema_version": "0.1", "status": status, "tcb_digest": digest or self.digest()}, **extra)
    def write_evidence(self):
        for n in ("supervisor-acceptance", "e01-verification"):
            put(os.path.join(self.rep, n + ".json"), self.evidence())
    def touch_tcb(self, name="kb-supervisor"):
        with open(self.tcb[name], "ab") as f:
            f.write(b"edited\n")
    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)

def only(crit, name):
    return sorted(k for k, v in crit.items() if not v) == [name]

# ---------------------------------------------------------------- the rc5 defect (ADR-001 §6)
# One passing scenario record, no S3 (orchestrator build) and no S5 (review) stage records: must NOT be G1_PASS.
lab = Lab()
H = "sha256:" + "a" * 64
defect_state = {"done": {"S1-S2": {"suite": H, "null_stub": {"public/scenarios/a.json": "fail"}},
                         "S4-r0": {"public/scenarios/a.json": {"verdict": "pass", "oracle": {"ok": True}}},
                         "S7": {"supervisor_probes_rc": 0, "e01": "VERIFIED"}}}
rep = quiet(R.g1_report, defect_state)
gate = json.load(open(os.path.join(R.KB, "reports", "g1-gate.json")))
check("g1_report with one passing scenario and no S3/S5 stage records is not G1_PASS (rc5 defect)", gate["status"] == "G1_INCOMPLETE", gate)
check("the written gate file agrees with the returned report", rep["gate"]["status"] == gate["status"], (rep["gate"], gate))
lab.close()

# ---------------------------------------------------------------- relay-gate (ADR-001 §6): every condition on its own
lab = Lab()
g = R.relay_gate_eval()
check("relay-gate: a complete lab passes, both providers cleared", g["status"] == "RELAY_PASS" and all(g["criteria"].values())
      and all(v["status"] == "PASS" for v in g["providers"].values()), g)
check("relay-gate record binds the TCB file hashes, the policy hash and the devset hash",
      g["tcb_digest"] == lab.digest() and len(g["tcb_files"]) == len(TCB_NAMES) and g["policy_hash"] and g["devset_sha256"])
lab.close()

def relay_negative(label, mutate, crit):
    lab = Lab()
    mutate(lab)
    g = R.relay_gate_eval()
    check("relay-gate: %s -> only %s fails, gate refused" % (label, crit), only(g["criteria"], crit) and g["status"] == "RELAY_FAIL", g["criteria"])
    lab.close()
def g0_status(l, **kw):
    put(os.path.join(l.rep, "g0-status.json"), dict({"status": "G0_PASS", "disabled_providers": [], "condition4": {"claude": "PASS", "codex": "PASS"}}, **kw))
relay_negative("G0 not passed", lambda l: g0_status(l, status="G0_FAIL"), "g0_pass")
relay_negative("g0-status.json missing", lambda l: os.remove(os.path.join(l.rep, "g0-status.json")), "g0_pass")
def edit_auth(l):
    a = json.load(open(os.path.join(R.KB, "authorization.json")))
    a["tiers"]["engineering"] = False
    put(os.path.join(R.KB, "authorization.json"), a)
relay_negative("authorization edited after approval (policy_hash mismatch)", edit_auth, "authorization_valid_policy_hash")
def unapprove(l):
    a = json.load(open(os.path.join(R.KB, "authorization.json")))
    a["approval"] = None
    put(os.path.join(R.KB, "authorization.json"), a)
relay_negative("authorization not approved", unapprove, "authorization_valid_policy_hash")
def no_tier(l):
    l.auth["tiers"]["benchmark"] = False
    l.write_auth()
relay_negative("benchmark tier not granted", no_tier, "authorization_valid_policy_hash")

def write_ev(l, n, obj=None, raw=None):
    put(os.path.join(l.rep, n + ".json"), raw if raw is not None else obj, raw=raw is not None)
for n, crit in (("supervisor-acceptance", "real_supervisor_acceptance"), ("e01-verification", "e01_independent_verification")):
    relay_negative("%s evidence missing" % n, lambda l, n=n: os.remove(os.path.join(l.rep, n + ".json")), crit)
    relay_negative("%s status FAIL" % n, lambda l, n=n: write_ev(l, n, l.evidence(status="FAIL")), crit)
    relay_negative("%s bound to another TCB digest" % n, lambda l, n=n: write_ev(l, n, l.evidence(digest="sha256:" + "0" * 64)), crit)
    relay_negative("%s with an undeclared extra field" % n, lambda l, n=n: write_ev(l, n, l.evidence(x=1)), crit)
    relay_negative("%s with a duplicate key" % n, lambda l, n=n: write_ev(l, n, raw=('{"schema_version":"0.1","status":"FAIL","status":"PASS","tcb_digest":"%s"}' % l.digest()).encode()), crit)
    relay_negative("%s with a float" % n, lambda l, n=n: write_ev(l, n, raw=('{"schema_version":"0.1","status":"PASS","tcb_digest":"%s","t":1.5}' % l.digest()).encode()), crit)
def ds(mut):
    def f(l):
        mut(l.devset)
        l.write_devset()
    return f
relay_negative("Development Set not frozen", ds(lambda d: d.update(frozen=False)), "devset_frozen_and_selftested")
relay_negative("Development Set task without a passing self-test", ds(lambda d: d["tasks"]["claude:t1"].update(valid=False)), "devset_frozen_and_selftested")
relay_negative("Development Set empty", ds(lambda d: d.update(tasks={})), "devset_frozen_and_selftested")
relay_negative("Development Set changed after freezing", lambda l: put(os.path.join(R.KB, "devset.json"), json.dumps(l.devset, sort_keys=True).encode() + b" ", raw=True), "devset_frozen_and_selftested")
relay_negative("Development Set missing", lambda l: os.remove(os.path.join(R.KB, "devset.json")), "devset_frozen_and_selftested")
def bad_line(l):
    with open(os.path.join(l.rep, "policy-hashes.txt"), "a") as f:
        f.write("not a hash line\n")
relay_negative("a malformed line in the TCB hash list", bad_line, "trusted_environment_intact")
lab = Lab()
os.remove(os.path.join(lab.rep, "policy-hashes.txt"))
g = R.relay_gate_eval()
check("relay-gate: no TCB hash list -> trusted environment not intact, gate refused", not g["criteria"]["trusted_environment_intact"] and g["status"] == "RELAY_FAIL")
lab.close()
for label, drop in (("a required member (the policy file managed-settings.json) is missing from the list", "managed-settings.json"),
                    ("a required member (kb-evaltool) is missing from the list", "kb-evaltool")):
    lab = Lab()
    path = os.path.join(lab.rep, "policy-hashes.txt")
    keep = [ln for ln in open(path).read().splitlines(True) if not ln.rstrip().endswith(drop)]
    put(path, "".join(keep).encode(), raw=True)
    g = R.relay_gate_eval()
    check("relay-gate: %s -> trusted environment not intact" % label, not g["criteria"]["trusted_environment_intact"] and g["status"] == "RELAY_FAIL")
    lab.close()
lab = Lab()
os.remove(lab.tcb["kb-probe"])
g = R.relay_gate_eval()
check("relay-gate: a listed TCB file no longer exists -> trusted environment not intact", not g["criteria"]["trusted_environment_intact"] and g["status"] == "RELAY_FAIL")
lab.close()
lab = Lab()
lab.touch_tcb("kb-probe")
g = R.relay_gate_eval()
check("relay-gate: a TCB file differs from its provisioning hash -> trusted environment not intact (evidence bound to the old digest fails too)",
      not g["criteria"]["trusted_environment_intact"] and g["status"] == "RELAY_FAIL")
lab.close()

# per provider: C01-C08 each required, exactly PASS, exactly once; the provider must not be disabled
for prov, other in (("claude", "codex"), ("codex", "claude")):
    for rid in R.c01_c08_ids(prov):
        for how in ("missing", "FAIL", "INCONCLUSIVE", "duplicated"):
            lab = Lab()
            if how == "missing":
                lab.online = [r for r in lab.online if r["id"] != rid]
            elif how == "duplicated":
                lab.online = lab.online + [dict(r) for r in lab.online if r["id"] == rid]
            else:
                lab.online = [dict(r, result=how) if r["id"] == rid else r for r in lab.online]
            put(os.path.join(lab.rep, "g0-online.json"), lab.online)
            g = R.relay_gate_eval()
            shared = rid == "C07-policy-unchanged"
            pc = g["providers"][prov]
            ok = pc["status"] == "FAIL" and not pc["criteria"]["c01_c08_all_pass"] and pc["criteria"]["not_disabled"] \
                and (g["providers"][other]["status"] == "FAIL") == shared
            check("relay-gate %s: %s is %s -> provider refused%s" % (prov, rid, how, " (shared check: both)" if shared else ", the other provider unaffected"), ok, g["providers"])
            lab.close()
    for label, kw in (("disabled by G0", {"disabled_providers": [prov]}), ("condition 4 not PASS", {"condition4": {"claude": "PASS", "codex": "PASS", prov: "FAIL"}})):
        lab = Lab()
        g0_status(lab, **kw)
        g = R.relay_gate_eval()
        check("relay-gate %s: %s -> only not_disabled fails for that provider" % (prov, label),
              only(g["providers"][prov]["criteria"], "not_disabled") and g["providers"][other]["status"] == "PASS" and g["status"] == "RELAY_PASS", g["providers"])
        lab.close()
lab = Lab()
lab.online = [r for r in lab.online if "minimal-call" not in r["id"]]
put(os.path.join(lab.rep, "g0-online.json"), lab.online)
check("relay-gate: no provider cleared -> RELAY_FAIL although every common condition holds", R.relay_gate_eval()["status"] == "RELAY_FAIL")
lab.close()

# ---------------------------------------------------------------- ADR-001 §7: a PASS is void once the TCB (or what it bound) changes
lab = Lab()
quiet(R.relay_gate)
check("require_gate: a fresh relay-gate is accepted for a cleared provider", refused(R.require_gate, "relay-gate", provider="claude") == "accepted")
lab.close()
def stale(label, mutate, needle, prov=None):
    lab = Lab()
    quiet(R.relay_gate)
    mutate(lab)
    got = refused(R.require_gate, "relay-gate", provider=prov)
    check("require_gate: %s -> refused (%s)" % (label, needle), needle in got, got)
    lab.close()
def regate(l, **kw):
    g = json.load(open(os.path.join(l.rep, "relay-gate.json")))
    g.update(kw)
    put(os.path.join(l.rep, "relay-gate.json"), g)
stale("a TCB file changed after the gate was issued", lambda l: l.touch_tcb("kb-relay"), "trusted environment")
def retouch(l):
    l.touch_tcb("kb-supervisor")
    l.write_tcb_list()
stale("a TCB file changed and the list was re-recorded (the old PASS still names the old digest)", retouch, "stale")
stale("authorization changed after the gate was issued", lambda l: (l.auth["tiers"].update(engineering=False), l.write_auth()), "stale")
stale("Development Set re-frozen after the gate was issued", lambda l: (l.devset["tasks"].update({"claude:t2": {"valid": True}}), l.write_devset()), "stale")
stale("provider not cleared by the gate", lambda l: regate(l, providers={"claude": {"status": "FAIL"}, "codex": {"status": "PASS"}}), "not cleared", prov="claude")
stale("gate file records RELAY_FAIL", lambda l: regate(l, status="RELAY_FAIL"), "has not passed")
stale("gate file is not valid JSON", lambda l: put(os.path.join(l.rep, "relay-gate.json"), b"{nope", raw=True), "has not passed")
stale("gate file missing", lambda l: os.remove(os.path.join(l.rep, "relay-gate.json")), "has not passed")

# Pilot and G2 (ADR-001 §6: the Pilot needs the relay-gate, not G1_PASS; G2 no longer waits for G1)
lab = Lab()
R.gate = lambda *a, **k: None
put(os.path.join(lab.rep, "g1-gate.json"), {"status": "G1_PASS"})
check("pilot: a G1_PASS alone no longer opens the Pilot (relay-gate required)", "relay-gate has not passed" in refused(R.pilot))
quiet(R.relay_gate)
lab.touch_tcb("kb-probe")
got = refused(R.pilot)
check("pilot: refused when a TCB file changed after the relay-gate was issued", "trusted environment" in got or "stale" in got, got)
lab.close()
lab = Lab()
os.remove(os.path.join(R.KB, "devset.json"))
check("pilot: refused without a frozen Development Set", "frozen" in refused(R.pilot))
lab.close()
lab = Lab()
os.remove(os.path.join(lab.rep, "e01-verification.json"))
got = refused(R.g2)
check("g2: refused without the E01 verification, and the message names the missing condition", "e01_independent_verification" in got, got)
lab.close()
lab = Lab()
put(os.path.join(lab.rep, "g1-gate.json"), {"status": "G1_FAIL"})
R.build_input = lambda *a, **k: "/dev/null"
R.run_attempt = lambda *a, **k: (_ for _ in ()).throw(R.Stop("reached run_attempt"))
check("g2: a failing or missing g1-gate does not block it (decoupled from the orchestrator)", refused(R.g2) == "reached run_attempt")
lab.close()

# ---------------------------------------------------------------- g1-gate (ADR-001 §6)
SUITE, ORCH0, ORCH1 = "sha256:" + "5" * 64, "sha256:" + "6" * 64, "sha256:" + "7" * 64
SCN = ["acceptance/public/scenarios/a.json", "acceptance/public/scenarios/b.json", "acceptance/holdout/scenarios/h1.json"]
FROZEN = [{"scenario": n, "sha256": sha(n.encode())} for n in SCN]
def rows(verdict="pass"):
    return [dict(f, verdict=verdict, failures=[], oracle={"ok": True, "violations": []}) for f in FROZEN]
def good_state(rounds=0):
    d = {"S1-S2": {"suite": SUITE, "attempt": "a1", "tries": 1, "null_stub": {n: "fail" for n in SCN}, "scenarios": FROZEN},
         "S3": {"orch": ORCH0, "attempt": "a2", "disputes": []}, "S7": {"supervisor_probes_rc": 0, "e01": "VERIFIED"}}
    orchs = [ORCH0, ORCH1]
    for i in range(rounds + 1):
        last = i == rounds
        d["S4-r%d" % i] = {"orch": orchs[i], "results": rows("pass" if last else "fail")}
        d["S5-r%d" % i] = {"orch": orchs[i], "attempt": "r%d" % i, "confirmed": [] if last else [{"id": "F-1"}], "advisory": []}
        if not last:
            d["S6-r%d" % i] = {"orch": orchs[i + 1], "attempt": "f%d" % i}
    return {"done": d}
def stamp(state):
    dg = R.tcb_digest(R.tcb_snapshot()[0])
    state["tcb"] = {k: dg for k in state["done"]}
    return state
def g1(state, frozen=FROZEN):
    return quiet(R.g1_report, state, frozen)

lab = Lab()
for rounds in (0, 1):
    rep = g1(stamp(good_state(rounds)))
    check("g1-gate: a complete record (%d fix round%s) passes with every criterion true" % (rounds, "" if rounds == 1 else "s"),
          rep["gate"]["status"] == "G1_PASS" and all(rep["gate"]["criteria"].values()), rep["gate"]["criteria"])
b = rep["gate"]["binding"]
check("g1-gate: the result is bound to the suite hash, the orchestrator hash, the scenario list and one hash per evidence record",
      b["suite"] == SUITE and b["orchestrator_artifact"] == ORCH1 and b["scenarios"] == FROZEN
      and b["evidence"]["S3"] == sha(R.canon(good_state(1)["done"]["S3"])) and set(b["evidence"]) == set(good_state(1)["done"]), b)
check("g1-gate: the file on disk carries the TCB digest and the file hashes", json.load(open(os.path.join(lab.rep, "g1-gate.json")))["tcb_digest"] == lab.digest())

def neg(label, crit, mutate, rounds=0, status="G1_FAIL"):
    st = good_state(rounds)
    mutate(st["done"])
    stamp(st)
    rep = g1(st)
    c = rep["gate"]["criteria"]
    check("g1-gate: %s -> only %s fails (%s)" % (label, crit, status), only(c, crit) and rep["gate"]["status"] == status, (rep["gate"]["status"], [k for k, v in c.items() if not v]))
def setk(path, v):
    def f(d):
        o = d
        for k in path[:-1]:
            o = o[k]
        o[path[-1]] = v
    return f
neg("an extra stage record that does not belong", "required_stages_complete", lambda d: d.update({"S6-r1": {"orch": ORCH1}}), status="G1_INCOMPLETE")
neg("suite hash malformed", "suite_verified", setk(["S1-S2", "suite"], "latest"))
neg("a scenario passed the null-stub", "null_stub_control_complete", setk(["S1-S2", "null_stub", SCN[0]], "pass"))
neg("a scenario has no null-stub verdict", "null_stub_control_complete", lambda d: d["S1-S2"]["null_stub"].pop(SCN[1]))
neg("a null-stub verdict for an unknown scenario", "null_stub_control_complete", lambda d: d["S1-S2"]["null_stub"].update({"acceptance/public/scenarios/zz.json": "fail"}))
neg("null-stub verdicts missing altogether", "null_stub_control_complete", lambda d: d["S1-S2"].pop("null_stub"))
neg("a scenario recorded twice in the final run", "scenario_list_equals_frozen_suite", lambda d: d["S4-r0"]["results"].append(dict(d["S4-r0"]["results"][0])))
neg("a scenario missing from the final run", "scenario_list_equals_frozen_suite", lambda d: d["S4-r0"]["results"].pop(2))
neg("an extra scenario in the final run", "scenario_list_equals_frozen_suite",
    lambda d: d["S4-r0"]["results"].append(dict(d["S4-r0"]["results"][0], scenario="acceptance/public/scenarios/zz.json", sha256="0" * 64)))
neg("a scenario file whose hash differs from the frozen one", "scenario_list_equals_frozen_suite", setk(["S4-r0", "results", 0, "sha256"], "0" * 64))
st = good_state(0)
st["done"]["S4-r0"]["results"] = {"a": 1}
rep = g1(stamp(st))
check("g1-gate: the final run results are not a list -> scenario list, pass and oracle criteria all fail, never G1_PASS",
      rep["gate"]["status"] == "G1_FAIL" and not rep["gate"]["criteria"]["scenario_list_equals_frozen_suite"])
neg("one scenario failed", "all_scenarios_pass", setk(["S4-r0", "results", 1, "verdict"], "fail"))
neg("one scenario inconclusive", "all_scenarios_pass", setk(["S4-r0", "results", 1, "verdict"], "inconclusive"))
neg("one scenario has no verdict", "all_scenarios_pass", lambda d: d["S4-r0"]["results"][1].pop("verdict"))
neg("oracle failed on one scenario", "oracle_ok_on_all_scenarios", setk(["S4-r0", "results", 0, "oracle"], {"ok": False, "violations": ["O3 x"]}))
neg("oracle result missing on one scenario", "oracle_ok_on_all_scenarios", setk(["S4-r0", "results", 0, "oracle"], None))
neg("an open confirmed defect", "no_open_confirmed_defects", setk(["S5-r0", "confirmed"], [{"id": "F-1", "violations": ["O1"]}]))
neg("confirmed defects not recorded as a list", "no_open_confirmed_defects", setk(["S5-r0", "confirmed"], None))
neg("a disputed test", "no_disputed_tests", setk(["S3", "disputes"], [{"id": "D-1"}]))
neg("disputes not recorded as a list", "no_disputed_tests", lambda d: d["S3"].pop("disputes"))
neg("real supervisor probes failed", "supervisor_real_probes", setk(["S7", "supervisor_probes_rc"], 1))
neg("real supervisor probes rc recorded as a bool", "supervisor_real_probes", setk(["S7", "supervisor_probes_rc"], False))
neg("real supervisor probes not run", "supervisor_real_probes", lambda d: d["S7"].pop("supervisor_probes_rc"))
neg("E01 not verified", "e01_handoff_verified", setk(["S7", "e01"], "BLOCKED"))
neg("S4 evidence names another orchestrator than the one built", "evidence_bound_to_one_orchestrator", setk(["S4-r0", "orch"], ORCH1))
neg("S5 evidence without the orchestrator hash", "evidence_bound_to_one_orchestrator", lambda d: d["S5-r0"].pop("orch"))
neg("orchestrator hash malformed everywhere", "evidence_bound_to_one_orchestrator", lambda d: [d[k].update(orch="kb.py") for k in ("S3", "S4-r0", "S5-r0")])
neg("fix round: S4 of the last round still ran the previous orchestrator", "evidence_bound_to_one_orchestrator", setk(["S4-r1", "orch"], ORCH0), rounds=1)
neg("fix round: S6 hash differs from what the next round ran", "evidence_bound_to_one_orchestrator", setk(["S6-r0", "orch"], ORCH0), rounds=1)
# stage presence, one required record at a time (other criteria that read the record fail as well, so the verdict is asserted)
for rounds, names in ((0, ["S1-S2", "S3", "S4-r0", "S5-r0", "S7"]), (1, ["S3", "S4-r0", "S5-r0", "S6-r0", "S4-r1", "S5-r1", "S7"])):
    for n in names:
        st = good_state(rounds)
        st["done"].pop(n)
        stamp(st)
        rep = g1(st)
        check("g1-gate: stage %s missing (%d fix round%s) -> incomplete, never G1_PASS" % (n, rounds, "" if rounds == 1 else "s"),
              rep["gate"]["status"] == "G1_INCOMPLETE" and not rep["gate"]["criteria"]["required_stages_complete"], rep["gate"]["status"])
st = good_state(0)
st["done"]["S1-S2"] = {"suite": None, "status": "BLOCKED"}
check("g1-gate: a suite that never verified is G1_FAIL", g1(stamp(st), None)["gate"]["status"] == "G1_FAIL")
st = good_state(0)
st["done"]["S3"] = {"orch": None, "attempt": "a2", "disputes": []}
st["done"].pop("S4-r0"); st["done"].pop("S5-r0")
check("g1-gate: an orchestrator that was never accepted (S3 without orch) is G1_FAIL, not a pending state", g1(stamp(st))["gate"]["status"] == "G1_FAIL")
# step(): evidence recorded under another TCB version is redone, evidence under the current one is reused
lab2 = Lab()
calls = []
state = {"done": {}}
R.step(state, "S3", lambda: calls.append(1) or {"v": len(calls)})
R.step(state, "S3", lambda: calls.append(1) or {"v": len(calls)})
check("step: a finished step recorded under the current TCB is not re-run", len(calls) == 1 and state["tcb"]["S3"] == lab2.digest(), calls)
lab2.touch_tcb("kb_scenario_exec.py"); lab2.write_tcb_list()
R.step(state, "S3", lambda: calls.append(1) or {"v": len(calls)})
check("step: after a TCB change the same step is re-run and re-recorded under the new digest", len(calls) == 2 and state["done"]["S3"] == {"v": 2} and state["tcb"]["S3"] == lab2.digest(), (calls, state))
state = {"done": {"S3": {"v": 0}}}
R.step(state, "S3", lambda: calls.append(1) or {"v": 9})
check("step: a record without any TCB digest (rc5 state) is re-run", state["done"]["S3"] == {"v": 9})
lab2.close()
lab = Lab()
check("g1-gate: no frozen suite manifest available -> never G1_PASS", g1(stamp(good_state(0)), None)["gate"]["status"] != "G1_PASS")
legacy = {"done": dict(good_state(0)["done"], **{"S4-r0": {SCN[0]: {"verdict": "pass", "oracle": {"ok": True}}}})}
check("g1-gate: an rc5-shaped S4 record is not G1_PASS and does not crash", g1(stamp(legacy))["gate"]["status"] != "G1_PASS")

# ADR-001 §7: evidence follows the TCB version
st = stamp(good_state(0))
st["tcb"]["S3"] = "sha256:" + "0" * 64
rep = g1(st)
check("g1-gate: one stage recorded under another TCB digest -> only evidence_current_with_tcb fails, incomplete (rerun)",
      only(rep["gate"]["criteria"], "evidence_current_with_tcb") and rep["gate"]["status"] == "G1_INCOMPLETE", rep["gate"]["criteria"])
st = stamp(good_state(0))
st.pop("tcb")
rep = g1(st)
check("g1-gate: no TCB digest recorded with the evidence -> incomplete", only(rep["gate"]["criteria"], "evidence_current_with_tcb") and rep["gate"]["status"] == "G1_INCOMPLETE")
st = stamp(good_state(0))
lab.touch_tcb("kb_evaltool.py")
rep = g1(st)
check("g1-gate: judging code changed after the evidence was recorded -> the old PASS is void (incomplete), nothing else changes",
      only(rep["gate"]["criteria"], "evidence_current_with_tcb") and rep["gate"]["status"] == "G1_INCOMPLETE", rep["gate"]["criteria"])
lab.close()
lab = Lab()
quiet(R.g1_report, stamp(good_state(0)), FROZEN)
check("require_gate: a fresh g1-gate is accepted", refused(R.require_gate, "g1-gate") == "accepted")
lab.touch_tcb("kb-evaltool")
lab.write_tcb_list()
check("require_gate: a g1-gate issued before a TCB change is stale after it (rerun required)", "stale" in refused(R.require_gate, "g1-gate"))
lab.close()

# ---------------------------------------------------------------- effective deadline (ADR-001 §4)
lab = Lab()
def dl(rec, prov="claude", bind=True):
    put(os.path.join(R.KB, "deadlines.json"), {prov: rec})
    if bind:
        lab.auth["deadlines"] = {prov: rec}
        lab.write_auth()
def eff(rec, bind=True):
    dl(rec, bind=bind)
    try:
        return R.effective_deadline("claude")
    except R.Stop as e:
        return str(e)
check("deadline: effective = authorization window end when it is earlier than the provider limit", eff({"authorization_window_end": 1000, "provider_limit": 5000, "effective": 1000}) == 1000)
check("deadline: effective = provider limit when it is earlier than the window end", eff({"authorization_window_end": 9000, "provider_limit": 5000, "effective": 5000}) == 5000)
check("deadline: no known provider limit -> the window end", eff({"authorization_window_end": 7000, "provider_limit": None, "effective": 7000}) == 7000)
check("deadline: a stored effective equal to the minimum is accepted", eff({"authorization_window_end": 1000, "provider_limit": 5000, "effective": 1000}) == 1000)
for label, rec in (("stored effective is not the minimum", {"authorization_window_end": 1000, "provider_limit": 5000, "effective": 5000}),
                   ("no authorization window yet", {"authorization_window_end": None, "provider_limit": 5000}),
                   ("authorization window missing", {"provider_limit": 5000}), ("window is a bool", {"authorization_window_end": True, "provider_limit": 5000}),
                   ("provider limit is a string", {"authorization_window_end": 1000, "provider_limit": "5000"}), ("rc5 bare number instead of a record", 5000)):
    check("deadline: %s -> refused" % label, isinstance(eff(rec), str) and ("fail closed" in eff(rec) or "not min" in eff(rec)), eff(rec))
os.remove(os.path.join(R.KB, "deadlines.json"))
for label, text in (("NaN window end", '{"claude": {"authorization_window_end": NaN, "provider_limit": 5000}}'),
                    ("Infinity window end", '{"claude": {"authorization_window_end": Infinity, "provider_limit": 5000}}'),
                    ("NaN provider limit", '{"claude": {"authorization_window_end": 1000, "provider_limit": NaN}}'),
                    ("duplicate key", '{"claude": {"authorization_window_end": 1000, "authorization_window_end": 9000, "provider_limit": 5000}}'),
                    ("not JSON", "{oops")):
    put(os.path.join(R.KB, "deadlines.json"), text.encode(), raw=True)
    check("deadline: %s -> fail closed" % label, "fail closed" in refused(R.effective_deadline, "claude"), refused(R.effective_deadline, "claude"))
os.remove(os.path.join(R.KB, "deadlines.json"))
# ADR-003 B4: bound to the approved authorization; a missing field is not an explicit null
check("deadline: an explicit null provider_limit is a known 'no limit' and is accepted", eff({"authorization_window_end": 7000, "provider_limit": None, "effective": 7000}) == 7000)
check("deadline: a missing provider_limit field fails closed (not read as null)", "no provider_limit field" in eff({"authorization_window_end": 7000, "effective": 7000}), eff({"authorization_window_end": 7000, "effective": 7000}))
dl({"authorization_window_end": 1000, "provider_limit": 5000, "effective": 1000})
put(os.path.join(R.KB, "deadlines.json"), {"claude": {"authorization_window_end": 9000, "provider_limit": 9000, "effective": 9000}})
check("deadline: deadlines.json edited after approval (differs from the approved record) -> fail closed", "approved authorization" in refused(R.effective_deadline, "claude"), refused(R.effective_deadline, "claude"))
dl({"authorization_window_end": 1000, "provider_limit": 5000, "effective": 1000}, bind=False)
a = json.load(open(os.path.join(R.KB, "authorization.json"))); a.pop("deadlines", None)
put(os.path.join(R.KB, "authorization.json"), a)
check("deadline: the approved authorization carries no deadlines -> fail closed", "approved authorization" in refused(R.effective_deadline, "claude"), refused(R.effective_deadline, "claude"))
dl({"authorization_window_end": 1000, "provider_limit": 5000, "effective": 1000}, bind=False)
lab.auth["deadlines"] = {"claude": {"authorization_window_end": 1000, "provider_limit": 5000, "effective": 1000}}
lab.write_auth()
put(os.path.join(R.KB, "deadlines.json"), {"claude": {"authorization_window_end": 1000, "provider_limit": 5000}})
check("deadline: a record without 'effective' differs from the approved one -> fail closed", "fail closed" in refused(R.effective_deadline, "claude"))
check("deadline: no deadlines.json -> fail closed", "fail closed" in refused(R.effective_deadline, "claude"))
dl({"authorization_window_end": 1000, "provider_limit": 5000}, prov="codex")
check("deadline: no record for the provider -> fail closed", "fail closed" in refused(R.effective_deadline, "claude"))
# gate() applies the minimum: a near window end stops an attempt although the provider limit is far away, and the reverse
GL = importlib.machinery.SourceFileLoader("kbrelay_i01_gate", RELAY_PATH)
GATE = importlib.util.module_from_spec(importlib.util.spec_from_loader("kbrelay_i01_gate", GL))
GL.exec_module(GATE)
GATE.KB, GATE.MIN_FREE_BYTES, GATE.log = R.KB, 0, lambda *a, **k: None
now = int(time.time())
def G(window, limit):
    dl({"authorization_window_end": window, "provider_limit": limit, "effective": limit if window is not None and limit < window else window})
    try:
        GATE.gate("engineering", provider="claude", timeout=60)
        return "ok"
    except GATE.Stop as e:
        return str(e)
far = now + 10 ** 7
check("gate: authorization window ends within the hour -> deadline guard, though the provider limit is far", "deadline guard" in G(now + 1800, far), G(now + 1800, far))
check("gate: provider limit within the hour -> deadline guard, though the authorization window is far", "deadline guard" in G(far, now + 1800), G(far, now + 1800))
check("gate: both far away -> the attempt may start", G(far, far) == "ok", G(far, far))
check("gate: no window end recorded -> fail closed", "fail closed" in G(None, far), G(None, far))
lab.close()


# ---------------------------------------------------------------- CC-012 task 5: D01 (per-launch provider check)
lab = Lab()
lab.online = [r for r in lab.online if r["id"] != "C03-codex-minimal-call"]          # Claude fully cleared, Codex C03 missing, nobody disabled
put(os.path.join(lab.rep, "g0-online.json"), lab.online)
launched = []
R.build_input = lambda *a, **k: "/dev/null"
R.run_attempt = lambda stage, adapter, *a, **k: (launched.append(adapter) or {"accepted_artifact": None})
R.TIMEOUT = {"author": 1, "pilot": 1}
quiet(R.g2)
check("D01 g2: Codex with C03 missing and not on the disabled list is NOT launched; Claude is", launched == ["claude"], launched)
rows = [json.loads(x) for x in open(os.path.join(R.RELAY, "uncovered.jsonl"))]
R.uncovered("g2", "codex", "again")
check("D01 the same (stage, provider) is recorded only once", len(open(os.path.join(R.RELAY, "uncovered.jsonl")).read().splitlines()) == 1)
check("D01 g2: the skipped provider is recorded as not covered", [(r["stage"], r["provider"]) for r in rows] == [("g2", "codex")], rows)
lab.close()
lab = Lab()
launched = []
def run_then_break(stage, adapter, *a, **k):
    launched.append(adapter)
    os.remove(os.path.join(lab.rep, "e01-verification.json"))        # a common condition stops holding after the first launch
    return {"accepted_artifact": None}
R.run_attempt = run_then_break
check("D01 g2: a common condition that fails between two launches stops the second one", "e01_independent_verification" in refused(R.g2) and launched == ["claude"], launched)
lab.close()
lab = Lab()
lab.online = [r for r in lab.online if not r["id"].startswith("C03-")]
put(os.path.join(lab.rep, "g0-online.json"), lab.online)
launched = []
check("D01 g2: no provider cleared -> refused before any launch", "no provider cleared" in refused(R.g2) and launched == [], launched)
lab.close()

# ---------------------------------------------------------------- pilot(): a provider that is not cleared is skipped and recorded, the other runs
lab = Lab()
task_root = os.path.join(lab.root, "taskroot")
os.makedirs(os.path.join(task_root, "tasks", "t1", "input"))
put(os.path.join(task_root, "tasks", "t1", "prompt.md"), b"do the task", raw=True)
put(os.path.join(lab.root, "spec", "prompts", "pilot.md"), b"pilot prompt", raw=True)
lab.devset = {"frozen": True, "tasks": {"claude:t1": {"valid": True, "source": "sha256:" + "1" * 64, "author_family": "anthropic",
                                                       "task": {"check_type": "driver", "version": "1", "dimension": "d"}}}}
lab.write_devset()
lab.online = [r for r in lab.online if r["id"] != "C03-claude-minimal-call"]          # Claude not cleared, Codex cleared, common conditions all hold
put(os.path.join(lab.rep, "g0-online.json"), lab.online)
quiet(R.relay_gate)
R.SPEC = os.path.join(lab.root, "spec")
R.extract_cas = lambda *a, **k: task_root
R.judge_driver_run = lambda *a, **k: "pass"
R.pilot_report = lambda *a, **k: None
ran = []
R.run_attempt = lambda stage, adapter, *a, **k: (ran.append(adapter) or {"attempt_id": "a-" + adapter, "started_at": now_i, "accepted_artifact": "sha256:" + "2" * 64, "outcome": "exit_ok"})
now_i = int(time.time())
os.makedirs(os.path.join(R.RELAY, "inputs"), exist_ok=True)
quiet(R.pilot)
rows = [json.loads(x) for x in open(os.path.join(R.RELAY, "pilot-results.jsonl"))]
check("pilot: the cleared provider (codex) runs, the not-cleared one (claude) does not", ran == ["codex"] and [r["adapter"] for r in rows] == ["codex"], (ran, rows))
unc = [json.loads(x) for x in open(os.path.join(R.RELAY, "uncovered.jsonl"))]
check("pilot: the skipped provider is written to uncovered.jsonl (once)", [(u["stage"], u["provider"]) for u in unc] == [("pilot", "claude")], unc)
quiet(R.pilot)
check("pilot: a rerun does not repeat the finished attempt and does not duplicate the uncovered row",
      ran == ["codex"] and len(open(os.path.join(R.RELAY, "uncovered.jsonl")).read().splitlines()) == 1, ran)
lab.close()
lab = Lab()
lab.online = [r for r in lab.online if "minimal-call" not in r["id"] or "codex" in r["id"]]
put(os.path.join(lab.rep, "g0-online.json"), lab.online)
quiet(R.relay_gate)
put(os.path.join(lab.rep, "e01-verification.json"), lab.evidence(status="FAIL"))
ran.clear()
check("pilot: a failing COMMON condition stops the Pilot (it is not a per-provider skip)", "e01_independent_verification" in refused(R.pilot) and ran == [], ran)
lab.close()

# ---------------------------------------------------------------- D02 (require_gate re-verifies the current conditions)
def after_issue(label, mutate, needle, prov=None, exc=R.Stop):
    lab = Lab()
    quiet(R.relay_gate)
    mutate(lab)
    try:
        R.require_gate("relay-gate", provider=prov)
        got = "accepted"
    except exc as e:
        got = str(e)
    except R.Stop as e:
        got = "WRONG TYPE: " + str(e)
    check("D02 %s -> refused (%s)" % (label, needle), needle in got, got)
    lab.close()
after_issue("E01 report deleted after the gate was issued", lambda l: os.remove(os.path.join(l.rep, "e01-verification.json")), "e01_independent_verification")
after_issue("E01 report changed to FAIL after the gate was issued", lambda l: put(os.path.join(l.rep, "e01-verification.json"), l.evidence(status="FAIL")), "e01_independent_verification")
after_issue("supervisor acceptance report deleted", lambda l: os.remove(os.path.join(l.rep, "supervisor-acceptance.json")), "real_supervisor_acceptance")
def c03_fail(l):
    l.online = [dict(r, result="FAIL") if r["id"] == "C03-claude-minimal-call" else r for r in l.online]
    put(os.path.join(l.rep, "g0-online.json"), l.online)
after_issue("Claude C03 turns FAIL after the gate was issued: launching Claude is refused as not cleared", c03_fail, "no longer cleared", prov="claude", exc=R.NotCleared)
lab = Lab()
quiet(R.relay_gate)
c03_fail(lab)
check("D02 the same C03 change does not stop Codex (only that provider is affected)", refused(R.require_gate, "relay-gate", provider="codex") == "accepted")
lab.close()
def disable(l):
    g0_status(l, disabled_providers=["claude"])
after_issue("Claude disabled after the gate was issued", disable, "no longer cleared", prov="claude", exc=R.NotCleared)
def devset_bytes(l):
    put(os.path.join(R.KB, "devset.json"), json.dumps(l.devset, sort_keys=True).encode() + b" ", raw=True)       # devset.sha256 untouched
after_issue("devset.json edited while devset.sha256 is unchanged", devset_bytes, "Development Set")
def devset_both(l):
    body = json.dumps(l.devset, sort_keys=True).encode() + b" "
    put(os.path.join(R.KB, "devset.json"), body, raw=True)
    put(os.path.join(R.KB, "devset.sha256"), sha(body).encode(), raw=True)
after_issue("devset.json and devset.sha256 both rewritten (the hash text matches the bytes, not what was issued)", devset_both, "stale")
lab = Lab()
quiet(R.relay_gate)
g = json.load(open(os.path.join(lab.rep, "relay-gate.json")))
check("D02 the recorded devset hash is the hash of the actual devset.json bytes", g["devset_sha256"] == sha(open(os.path.join(R.KB, "devset.json"), "rb").read()))
lab.close()

# ---------------------------------------------------------------- D03 (strict parsing everywhere a gate reads JSON)
lab = Lab()
def raw(path, text): put(path, text.encode(), raw=True)
check("D03 jload: a missing file is the default, not an error", R.jload(os.path.join(R.KB, "nope.json"), default="d") == "d")
raw(os.path.join(R.RELAY, "g1-state.json"), '{"done": {"S3": {"orch": "a"}, "S3": {"orch": "b"}}}')
check("D03 g1: a duplicate stage key in g1-state.json stops the run (not silently overwritten)", "corrupt or not strict" in refused(R.g1), refused(R.g1))
raw(os.path.join(R.RELAY, "g1-state.json"), '{"done": {"S3": ')
check("D03 g1: a truncated g1-state.json is corrupt, never an empty state", "corrupt or not strict" in refused(R.g1))
raw(os.path.join(R.RELAY, "g1-state.json"), '{"done": {}, "t": NaN}')
check("D03 g1: NaN in g1-state.json is refused", "corrupt or not strict" in refused(R.g1))
for label, text in (("1e999 (lexically valid, parses to Infinity)", '{"done": {}, "t": 1e999}'), ("-1e999", '{"done": {}, "t": -1e999}'), ("1E400", '{"done": {}, "t": 1E400}')):
    raw(os.path.join(R.RELAY, "g1-state.json"), text)
    check("D03 g1: %s in g1-state.json is refused" % label, "corrupt or not strict" in refused(R.g1), refused(R.g1))
check("D03 strict_jload: 1e999 makes a gate input unreadable (None)", (raw(os.path.join(lab.rep, "g0-status.json"), '{"status": "G0_PASS", "t": 1e999}'), R.strict_jload(os.path.join(lab.rep, "g0-status.json")))[1] is None)
put(os.path.join(lab.rep, "g0-status.json"), {"status": "G0_PASS", "disabled_providers": [], "condition4": {"claude": "PASS", "codex": "PASS"}})
# a state file that exists must hold an object; a missing one is the default (G1 and G2)
for name, runner in (("g1-state.json", R.g1), ("g2-state.json", R.g2)):
    for label, text in (("null", "null"), ("an array", "[]"), ("a string", '"x"'), ("a number", "0"), ("true", "true"), ("an empty file", "")):
        raw(os.path.join(R.RELAY, name), text)
        got = refused(runner)
        check("D03 %s holding %s is refused (not read as an empty state)" % (name, label), "corrupt or not strict" in got or "must hold a JSON object" in got, got)
    os.remove(os.path.join(R.RELAY, name))
check("D03 a missing g1-state.json is the default initial state", R.jload_obj(os.path.join(R.RELAY, "g1-state.json"), {"done": {}}) == {"done": {}})
for name, runner, text in (("g1-state.json", R.g1, "{}"), ("g1-state.json", R.g1, '{"x": 1}'), ("g2-state.json", R.g2, "{}"), ("g2-state.json", R.g2, '{"tasks": {}}')):
    raw(os.path.join(R.RELAY, name), text)
    got = refused(runner)
    check("D03 %s holding %s lacks required keys: a clean Stop, not a KeyError later" % (name, text), "lacks required keys" in got, got)
os.remove(os.path.join(R.RELAY, "g2-state.json"))
os.remove(os.path.join(R.RELAY, "g1-state.json"))
os.makedirs(os.path.join(R.RELAY, "g1-state.json"))
check("D03 a directory in place of the state file is a clean Stop", "cannot be read" in refused(R.g1), refused(R.g1))
os.rmdir(os.path.join(R.RELAY, "g1-state.json"))
check("D03 a complete state object is accepted", (raw(os.path.join(R.RELAY, "g1-state.json"), '{"done": {}}'), R.jload_obj(os.path.join(R.RELAY, "g1-state.json"), {"done": {}}))[1] == {"done": {}})
raw(os.path.join(R.RELAY, "g1-state.json"), '{"done": {}, "started_at": 1765300000.25}')
check("D03 jload: a legitimate float timestamp in the relay's own record is NOT refused", R.jload(os.path.join(R.RELAY, "g1-state.json"))["started_at"] == 1765300000.25)
R.run_attempt = lambda *a, **k: (_ for _ in ()).throw(R.Stop("reached run_attempt"))
quiet(R.relay_gate)
raw(os.path.join(lab.rep, "relay-gate.json"), '{"status": "RELAY_FAIL", "status": "RELAY_PASS"}')
check("D03 require_gate: a duplicate 'status' key in the gate file is refused", "corrupt or not strict" in refused(R.require_gate, "relay-gate"), refused(R.require_gate, "relay-gate"))
raw(os.path.join(lab.rep, "relay-gate.json"), '{"status": "RELAY_PASS", "tcb_digest": NaN}')
check("D03 require_gate: NaN in the gate file is refused", "corrupt or not strict" in refused(R.require_gate, "relay-gate"))
raw(os.path.join(lab.rep, "g0-status.json"), '{"status": "G0_FAIL", "status": "G0_PASS", "disabled_providers": []}')
check("D03 relay-gate: a duplicate key in g0-status.json makes the G0 condition False", only(R.relay_gate_eval()["criteria"], "g0_pass"))
lab.close()
lab = Lab()
raw(os.path.join(lab.rep, "g0-online.json"), json.dumps(lab.online)[:-1] + ', {"id": "x", "n": NaN}]')
g = R.relay_gate_eval()
check("D03 relay-gate: NaN in g0-online.json -> no provider cleared, gate refused", g["status"] == "RELAY_FAIL" and all(v["status"] == "FAIL" for v in g["providers"].values()))
lab.close()
lab = Lab()
raw(os.path.join(R.KB, "authorization.json"), '{"tiers": {"benchmark": true, "benchmark": false}}')
check("D03 relay-gate: a duplicate key in authorization.json -> authorization condition False", not R.relay_gate_eval()["criteria"]["authorization_valid_policy_hash"])
GATE.KB = R.KB
try:
    GATE.gate("benchmark"); got = "accepted"
except GATE.Stop as e:
    got = str(e)
check("D03 gate(): a duplicate key in authorization.json is refused as corrupt", "corrupt or not strict" in got, got)
raw(os.path.join(R.KB, "devset.json"), '{"frozen": true, "frozen": false, "tasks": {"a": {"valid": true}}}')
put(os.path.join(R.KB, "devset.sha256"), sha(open(os.path.join(R.KB, "devset.json"), "rb").read()).encode(), raw=True)
check("D03 devset: duplicate keys make it unreadable (even when the hash file matches)", R.devset_errors() == ["Development Set changed after freezing (unreadable)"], R.devset_errors())
lab.close()

# ---------------------------------------------------------------- relay public list and prompts: fake-evaluator replaces mock-agent
src = open(RELAY_PATH, encoding="utf-8").read()
check("relay: the public list given to the orchestrator author contains acceptance/fake-evaluator", '"acceptance/fake-evaluator"' in src.split("public = [", 1)[1].split("]", 1)[0])
check("relay: no mock-agent entry remains in the relay", "mock-agent" not in src)
check("relay: the suite author prompt asks for fake-evaluator and not mock-agent", "fake-evaluator" in R.G1_TEXT["suite"] and "mock-agent" not in R.G1_TEXT["suite"])
prompt = open(os.path.join(HERE, "..", "g0", "spec", "prompts", "claude-code.md"), encoding="utf-8").read()
check("suite author prompt: the delivery structure lists fake_evaluator.py, not mock-agent", "acceptance/fake-evaluator/fake_evaluator.py" in prompt and "mock-agent" not in prompt)
suite = tempfile.mkdtemp()
for sub, n in (("public", "a"), ("holdout", "h1"), ("holdout", "h2"), ("holdout", "h3")):
    put(os.path.join(suite, "acceptance", sub, "scenarios", n + ".json"), {"x": 1})
R.evt = lambda *a, **k: {"ok": True, "errors": []}
names = ["acceptance/fake-supervisor/fake_supervisor.py", "acceptance/fake-evaluator/fake_evaluator.py", "acceptance/null-stub/kb.py"]
check("suite_ok: a suite with fake-supervisor, fake-evaluator and null-stub is structurally fine", R.suite_ok(suite, {"deliverable_names": names}) == [])
check("suite_ok: a suite without fake_evaluator.py is refused", R.suite_ok(suite, {"deliverable_names": names[:1] + names[2:]}) == ["missing acceptance/fake-evaluator/fake_evaluator.py"])
shutil.rmtree(suite, ignore_errors=True)

# ---------------------------------------------------------------- g0-host.ps1 prompts follow ADR-001 §4
ps = open(os.path.join(HERE, "..", "g0", "g0-host.ps1"), encoding="ascii").read()
check("g0-host.ps1: asks for the provider usage limit and the authorization window end separately", "provider usage limit" in ps and "Authorization window end" in ps)
check("g0-host.ps1: states the effective deadline as the earlier of the two, not 'the card deadlines'",
      "effective deadline" in ps and "the earlier of the authorization window end" in ps and "card deadlines" not in ps)
check("g0-host.ps1: stores deadlines per provider with all three values", "authorization_window_end" in ps and "provider_limit" in ps and "effective =" in ps)

print("FAILS", fails)
sys.exit(1 if fails else 0)
