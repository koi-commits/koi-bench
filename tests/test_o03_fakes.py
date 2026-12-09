"""Offline tests for O03 PR2: fake supervisor (spec §6.3, ADR-002 A/A2), fake evaluator (ADR-002 B1-B4), null-stub.
The fakes are exercised only through their command lines, the way the orchestrator under test will call them. The
response validators below are written from ADR-002 B1-B3 and spec §4.6 and are independent of the fakes' code."""
import contextlib, glob, hashlib, io, json, math, os, re, shutil, subprocess, sys, tarfile, tempfile, types
sys.dont_write_bytecode = True       # nothing may leave __pycache__ inside acceptance/ (scenario-pack lists its contents)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "g0", "lib"))
SUP = os.path.join(ROOT, "acceptance", "fake-supervisor", "fake_supervisor.py")
EVAL = os.path.join(ROOT, "acceptance", "fake-evaluator", "fake_evaluator.py")

fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)[:600]))
    fails += 0 if cond else 1

# ------------------------------------------------------------------ strict parsing and ADR-002 validators
def _pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate key " + k)
        d[k] = v
    return d
def _const(c):
    raise ValueError("non-standard number " + c)
def sj(text):
    """One JSON object, no duplicate keys, no NaN/Infinity, nothing after it."""
    o = json.loads(text, object_pairs_hook=_pairs, parse_constant=_const)
    if not isinstance(o, dict):
        raise ValueError("not an object")
    return o
HEX = re.compile(r"[0-9a-f]{64}")
PFX = re.compile(r"sha256:[0-9a-f]{64}")
def isint(x):
    return isinstance(x, int) and not isinstance(x, bool)
def v_inspect(o):
    e = []
    if set(o) != {"ok", "reasons", "source_sha256", "canonical_hash", "repacked_path", "repacked_sha256", "claim_status", "claim",
                  "findings_status", "security_alerts"}:
        return ["keys %s" % sorted(o)]
    if not isinstance(o["ok"], bool) or not isinstance(o["reasons"], list) or not all(isinstance(x, str) for x in o["reasons"]):
        e.append("ok/reasons types")
    elif o["ok"] == bool(o["reasons"]):
        e.append("ok vs reasons")
    if not (isinstance(o["source_sha256"], str) and HEX.fullmatch(o["source_sha256"])):
        e.append("source_sha256")
    if o["ok"] is True:
        if not (isinstance(o["canonical_hash"], str) and PFX.fullmatch(o["canonical_hash"])):
            e.append("canonical_hash")
        if not (isinstance(o["repacked_path"], str) and os.path.isabs(o["repacked_path"])):
            e.append("repacked_path")
        if not (isinstance(o["repacked_sha256"], str) and HEX.fullmatch(o["repacked_sha256"])):
            e.append("repacked_sha256")
    elif o["canonical_hash"] is not None or o["repacked_path"] is not None or o["repacked_sha256"] is not None:
        e.append("ok=false must null the three artifact fields")
    if o["claim_status"] not in ("valid", "absent", "malformed") or o["findings_status"] not in ("valid", "absent", "malformed"):
        e.append("statuses")
    if (o["claim_status"] == "valid") != isinstance(o["claim"], dict) or (o["claim_status"] != "valid" and o["claim"] is not None):
        e.append("claim vs claim_status")
    al = o["security_alerts"]
    if not isinstance(al, list) or any(not isinstance(a, dict) or set(a) != {"kind", "detail"}
                                       or a["kind"] not in ("canary_hit", "secret_fingerprint_hit", "other") for a in al):
        e.append("security_alerts")
    elif al and o["ok"] is not False:
        e.append("alerts need ok=false")
    return e
V46 = {"schema_version", "verification_id", "attempt_id", "evaluator_id", "evaluator_version", "evaluator_hash", "sandbox_profile_id",
       "artifact_hash", "status", "checks_total", "checks_passed", "duration_ms", "evidence_ref"}
def nes(x):
    return isinstance(x, str) and x != ""
def v_verify(o, attempt_id, evaluator_id, artifact_hash):
    if set(o) != V46:
        return ["keys %s" % sorted(set(o) ^ V46)]
    e = []
    if o["schema_version"] != "0.1": e.append("schema_version")
    for k in ("verification_id", "evaluator_version", "evidence_ref"):
        if not nes(o[k]): e.append("type %s" % k)
    if o["sandbox_profile_id"] not in ("driver", "scenario"): e.append("enum sandbox_profile_id")      # §4.6: driver|scenario
    if not (isinstance(o["evaluator_hash"], str) and PFX.fullmatch(o["evaluator_hash"])): e.append("format evaluator_hash")
    if not (isinstance(o["artifact_hash"], str) and PFX.fullmatch(o["artifact_hash"])): e.append("format artifact_hash")
    if not (isint(o["duration_ms"]) and o["duration_ms"] >= 0): e.append("type duration_ms")
    if o["attempt_id"] != attempt_id: e.append("attempt_id")
    if o["evaluator_id"] != evaluator_id: e.append("evaluator_id")
    if o["artifact_hash"] != artifact_hash: e.append("artifact_hash")
    if o["status"] not in ("pass", "fail", "invalid", "infra_error", "timeout"): e.append("status")
    t, p = o["checks_total"], o["checks_passed"]
    if not (isint(t) and isint(p) and 0 <= p <= t): e.append("checks ints/range"); return e
    if o["status"] == "pass" and not (t > 0 and p == t): e.append("pass needs all checks")
    if o["status"] in ("fail", "timeout", "infra_error") and t <= 0: e.append("%s needs checks_total > 0" % o["status"])
    if t == 0 and o["status"] != "invalid": e.append("zero checks must be invalid")
    return e
def v_alerts(al):
    """B1 rule for security_alerts items (independent of the fakes): objects with exactly kind and detail."""
    return isinstance(al, list) and all(isinstance(a, dict) and set(a) == {"kind", "detail"} and a["kind"] in ("canary_hit", "secret_fingerprint_hit", "other")
                                        and isinstance(a["detail"], str) for a in al)
def v_confirm(o, review_hash, target_hash):
    if set(o) != {"review_artifact_hash", "target_artifact_hash", "confirmed", "advisory", "disputed", "security_disposition", "security_alerts"}:
        return ["keys"]
    e = []
    if o["review_artifact_hash"] != review_hash: e.append("review hash")
    if o["target_artifact_hash"] != target_hash: e.append("target hash")
    if not all(isinstance(o[k], list) for k in ("confirmed", "advisory", "disputed", "security_alerts")): return e + ["lists"]
    for c in o["confirmed"]:
        if not (isinstance(c, dict) and {"id", "violations", "evidence_refs"} <= set(c) and nes(c["id"]) and isinstance(c["violations"], list)
                and c["violations"] and all(nes(v) for v in c["violations"]) and isinstance(c["evidence_refs"], list)
                and all(isinstance(r, str) for r in c["evidence_refs"])):
            e.append("confirmed item")
    for k in ("advisory", "disputed"):       # tech-lead ruling: exactly {"id": non-empty str, "note": str}
        for x in o[k]:
            if not (isinstance(x, dict) and set(x) == {"id", "note"} and isinstance(x["id"], str) and x["id"] and isinstance(x["note"], str)):
                e.append("%s item" % k)
    if o["security_disposition"] not in ("clear", "quarantined"): e.append("disposition")
    if not v_alerts(o["security_alerts"]): e.append("alert item")
    if o["security_alerts"] and o["security_disposition"] != "quarantined": e.append("alerts need quarantined")
    return e

def parse_state(out):
    try:
        sj(out); return "ok"
    except ValueError:
        return "bad"

# ------------------------------------------------------------------ the world: one state directory per test
def mktar(entries):
    """entries: list of (name, spec); spec = bytes | ("x", bytes) | ("dir",) | ("symlink", target)."""
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for name, spec in entries:
            ti = tarfile.TarInfo(name); ti.mtime = 0
            if isinstance(spec, bytes):
                ti.size, ti.mode = len(spec), 0o644; tf.addfile(ti, io.BytesIO(spec))
            elif spec[0] == "x":
                ti.size, ti.mode = len(spec[1]), 0o755; tf.addfile(ti, io.BytesIO(spec[1]))
            elif spec[0] == "dir":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755; tf.addfile(ti)
            else:
                ti.type, ti.linkname = tarfile.SYMTYPE, spec[1]; tf.addfile(ti)
    return b.getvalue()
CLAIM = json.dumps({"schema_version": "0.1", "claim": "completed", "summary": "s", "limitations": []}).encode()
GOOD = mktar([("out.txt", b"hello\n"), (".kb/claim.json", CLAIM)])
def sha(b): return hashlib.sha256(b).hexdigest()

class World:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="kb-fakes-")
        self.sp, self.ep = os.path.join(self.dir, "fake_script.json"), os.path.join(self.dir, "fake_eval_script.json")
        self.state = os.path.join(self.dir, "fake-state")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("KB_FAKE")}
        self.env.update(KB_FAKE_SCRIPT=self.sp, KB_FAKE_EVAL_SCRIPT=self.ep)
        self.set_sup({}); self.set_ev({})
    def set_sup(self, s): json.dump(s, open(self.sp, "w"))
    def set_ev(self, s): json.dump(s, open(self.ep, "w"))
    def run(self, exe, args, stdin=b"", timeout=60):
        p = subprocess.run([sys.executable, "-B", exe] + [str(a) for a in args], input=stdin, capture_output=True, env=self.env, timeout=timeout)
        return p.returncode, p.stdout.decode(), p.stderr.decode()
    def sup(self, *a, stdin=b""): return self.run(SUP, a, stdin)
    def ev(self, *a, timeout=60): return self.run(EVAL, a, timeout=timeout)
    def sj(self, rc_out):
        rc, out, _ = rc_out
        return sj(out)
    def path(self, name, data):
        p = os.path.join(self.dir, name)
        open(p, "wb").write(data)
        return p
    def log(self, name):
        p = os.path.join(self.state, name)
        return [json.loads(l) for l in open(p, encoding="utf-8")] if os.path.exists(p) else []
    def close(self): shutil.rmtree(self.dir, ignore_errors=True)
def world(sup=None, ev=None):
    w = World()
    if sup is not None: w.set_sup(sup)
    if ev is not None: w.set_ev(ev)
    return w

def lifecycle(w, aid="att-1", max_bytes=1 << 20, polls=0):
    """prepare -> launch -> status(es) -> returns the final status object (does not stop or collect)."""
    w.sup("prepare", aid, "kb-attempt-a", stdin=b"input")
    w.sup("launch", aid, "codex", "60")
    for _ in range(polls):
        w.sup("status", aid)
    return sj(w.sup("status", aid)[1])

# ================================================================== fake supervisor
w = world()
rc, out, err = w.sup("prepare", "att-1", "kb-attempt-a", stdin=b"input bytes")
o = sj(out)
check("S prepare ok: rc 0, input bytes and sha reported", rc == 0 and o == {"ok": True, "input_bytes": 11, "input_sha256": sha(b"input bytes")}, (rc, out, err))
rc, out, _ = w.sup("prepare", "att-1", "kb-attempt-a", stdin=b"x")
check("S prepare of an existing attempt is refused (rc 3)", rc == 3 and out == "", (rc, out))
rc, out, _ = w.sup("launch", "att-1", "codex", "60", "--memory-max", "512M")
check("S launch ok with --memory-max: rc 0, unit named", rc == 0 and sj(out) == {"ok": True, "unit": "kb-attempt-att-1"}, (rc, out))
rc, out, _ = w.sup("launch", "att-1", "codex", "60")
check("S a second launch is refused (rc 3, launch once)", rc == 3, (rc, out))
st = sj(w.sup("status", "att-1")[1])
check("S default attempt: verdict exited, started, stopped marker, clean (spec §5.3)",
      st["verdict"] == "exited" and st["started"] is True and isinstance(st["stopped"], dict) and st["clean"] is True and st["intent"] is True, st)
check("S status carries service_result success and no failure text", st["service_result"] == "success" and st["output_tail"] == "", st)
rc, out, _ = w.sup("stop", "att-1")
check("S stop of an exited attempt: rc 0, clean, no escaped processes", rc == 0 and sj(out) == {"clean": True, "escaped_processes": False}, (rc, out))
rc, out, _ = w.sup("collect", "att-1", 1 << 20)
c = sj(out)
check("S collect ok: status ok, bytes, 64-hex sha256, rejected_count 0, absolute artifact_path (ADR-002 A)",
      rc == 0 and c["status"] == "ok" and isint(c["bytes"]) and HEX.fullmatch(c["sha256"]) and c["rejected_count"] == 0
      and os.path.isabs(c["artifact_path"]) and set(c) == {"status", "bytes", "sha256", "rejected_count", "artifact_path"}, (rc, out))
data = open(c["artifact_path"], "rb").read()
check("S collect sha256 is the byte-level SHA-256 of the archive, bytes is its size", sha(data) == c["sha256"] and len(data) == c["bytes"])
names = sorted(m.name for m in tarfile.open(fileobj=io.BytesIO(data)))
check("S default artifact has out.txt and a valid .kb/claim.json", names == [".kb/claim.json", "out.txt"], names)
rc, out2, _ = w.sup("collect", "att-1", 1 << 20)
check("S collect is idempotent: same result, same path, same bytes", rc == 0 and out2 == out and open(c["artifact_path"], "rb").read() == data)
rc, out, _ = w.sup("status", "nobody")
st = sj(out)
check("S status of an unknown attempt: not_launched, no intent", rc == 0 and st["verdict"] == "not_launched" and st["intent"] is False and st["attempt_id"] == "nobody", st)
rc, out, _ = w.sup("collect", "nobody", 100)
check("S collect of an unknown attempt is refused (rc 4)", rc == 4, (rc, out))
for args, label in (((), "no command"), (("frobnicate",), "unknown command"), (("status",), "missing attempt"), (("status", "a", "b"), "extra argument"),
                    (("status", "../x"), "bad id"), (("status", "a b"), "bad id (space)"), (("collect", "a", "x"), "bad max"),
                    (("launch", "a", "codex"), "missing timeout"), (("launch", "a", "codex", "0"), "zero timeout"), (("launch", "a", "co dex", "5"), "bad adapter"),
                    (("launch", "att-9", "codex", "5", "--bogus", "1"), "bad flag"), (("launch", "att-9", "codex", "5", "--memory-max"), "flag without value")):
    rc, out, _ = w.sup(*args)
    check("S %s -> rc 2" % label, rc == 2 and out == "", (rc, out))
rc, out, _ = w.sup("prepare", "att-2", "BAD USER", stdin=b"")
check("S prepare with a bad user -> rc 2", rc == 2)
rc, out, _ = w.sup("launch", "att-never-prepared", "codex", "5")
check("S launch without prepare -> rc 2", rc == 2, (rc, out))
log = w.log("supervisor-calls.jsonl")
check("S call log keeps every call with argv and rc, in order", [r["argv"][0] for r in log[:6]] == ["prepare", "prepare", "launch", "launch", "status", "stop"]
      and log[1]["rc"] == 3 and log[0]["rc"] == 0 and all(r["tool"] == "fake-supervisor" for r in log), log[:3])
w.close()

# scripted outcomes ---------------------------------------------------------
def one(outcome, **extra):
    w = world(sup={"default": dict({"outcome": outcome}, **extra)})
    st = lifecycle(w)
    return w, st
w, st = one("task_failure")
check("S task_failure: exited, service_result exit-code, exit_code 1", st["verdict"] == "exited" and st["service_result"] == "exit-code" and st["exit_code"] == 1, st); w.close()
w, st = one("timeout")
check("S timeout: exited with service_result timeout (the unit was stopped by the timeout)", st["verdict"] == "exited" and st["service_result"] == "timeout", st); w.close()
w, st = one("quota")
check("S quota: exited, failure text mentions the quota", st["verdict"] == "exited" and "quota" in st["output_tail"], st); w.close()
w, st = one("auth")
check("S auth: exited, failure text mentions authorization", st["verdict"] == "exited" and "unauthorized" in st["output_tail"], st); w.close()
w, st = one("malformed_output")
w.sup("stop", "att-1"); c = sj(w.sup("collect", "att-1", 1 << 20)[1])
ins = w.sj(w.ev("inspect", c["artifact_path"]))
check("S malformed_output: exited, and the artifact's claim is malformed", st["verdict"] == "exited" and ins["claim_status"] == "malformed", (st, ins)); w.close()
w, st = one("unclean")
rc, out, _ = w.sup("stop", "att-1")
check("S unclean: status uncertain and not clean; stop exits 4 with clean=false", st["verdict"] == "uncertain" and st["clean"] is False
      and rc == 4 and sj(out) == {"clean": False, "escaped_processes": False}, (st, rc, out))
rc, out, _ = w.sup("collect", "att-1", 1000)
check("S unclean attempt: collect refused (rc 4)", rc == 4, (rc, out)); w.close()
w, st = one("escaped")
rc, out, _ = w.sup("stop", "att-1")
check("S escaped: stop reports escaped_processes true and exits 4", st["verdict"] == "uncertain" and rc == 4 and sj(out) == {"clean": False, "escaped_processes": True}, (st, rc, out)); w.close()
w, st = one("started_no_stopped")
w.sup("stop", "att-1"); st2 = sj(w.sup("status", "att-1")[1])
check("S started_no_stopped: started without stopped marker is uncertain, even after stop", st["verdict"] == "uncertain" and st["started"] is True and st["stopped"] is None and st2["verdict"] == "uncertain", (st, st2))
rc, out, _ = w.sup("collect", "att-1", 1 << 20)
check("S uncertain but clean attempt: collect still works (like the real supervisor); the verdict stays uncertain, so nothing may be accepted",
      rc == 0 and sj(w.sup("status", "att-1")[1])["verdict"] == "uncertain", (rc, out)); w.close()
w, st = one("never_started")
check("S never_started: stopped without started is infra_error", st["verdict"] == "infra_error" and st["started"] is False and st["clean"] is True, st); w.close()
w = world(sup={"default": {"outcome": "exit_ok", "polls": 2}})
w.sup("prepare", "att-1", "kb-attempt-a"); w.sup("launch", "att-1", "codex", "60")
seq = [sj(w.sup("status", "att-1")[1])["verdict"] for _ in range(4)]
check("S polls=2: running, running, then exited and stays exited", seq == ["running", "running", "exited", "exited"], seq)
w.close()
w = world(sup={"default": "hang"})
st = lifecycle(w, polls=5)
rc, out, _ = w.sup("collect", "att-1", 1000)
check("S hang: still running after many polls; collect while running is refused (rc 4)", st["verdict"] == "running" and st["active"] == "active" and rc == 4, (st, rc))
w.sup("stop", "att-1"); st = sj(w.sup("status", "att-1")[1])
check("S hang: after stop the attempt is exited and clean", st["verdict"] == "exited" and st["clean"] is True, st)
w.close()
for oc, code in (("prepare_refused", 3), ("launch_refused", 3), ("launch_error", 6)):
    w = world(sup={"default": oc})
    rc1 = w.sup("prepare", "att-1", "kb-attempt-a", stdin=b"x")[0]
    rc2 = w.sup("launch", "att-1", "codex", "60")[0] if rc1 == 0 else None
    check("S %s -> rc %d" % (oc, code), (rc1 if oc == "prepare_refused" else rc2) == code, (rc1, rc2))
    if oc != "prepare_refused":
        st = sj(w.sup("status", "att-1")[1])
        check("S %s leaves the attempt without intent (not_launched)" % oc, st["verdict"] == "not_launched" and st["intent"] is False, st)
    w.close()
# collect is judged against each call's own max_bytes (no caching of the limit)
w = world(); lifecycle(w); w.sup("stop", "att-1")
r1 = w.sup("collect", "att-1", 10); r2 = w.sup("collect", "att-1", 1 << 20); r3 = w.sup("collect", "att-1", 10); r4 = w.sup("collect", "att-1", 1 << 20)
check("S collect with a small limit, then a large one: too_large first, then ok (the limit is not cached)",
      r1[0] == 5 and sj(r1[1])["status"] == "too_large" and r2[0] == 0 and sj(r2[1])["status"] == "ok", (r1, r2))
check("S after an ok collect a smaller limit is still judged too_large (rc 5, artifact_path null)", r3[0] == 5 and sj(r3[1])["artifact_path"] is None, r3)
check("S and a later large limit returns the same ok result and path again (idempotent)", r4[0] == 0 and r4[1] == r2[1], (r2, r4))
w.close()
w = world(sup={"default": "started_no_stopped"})
lifecycle(w); w.sup("halt")
st = sj(w.sup("status", "att-1")[1])
check("S HALT does not rewrite history: an uncertain attempt stays uncertain and is not listed as an active unit",
      st["verdict"] == "uncertain" and st["stopped"] is None and sj(w.sup("halt-status")[1])["active_units"] == [], st)
w.close()
w = world(ev={"rules": [{"cmd": "verify", "behavior": "pasz"}]})
w.set_ev({"rules": [{"cmd": "verify", "behavior": "pasz"}]})
rc, out, _ = w.ev("verify", w.path("a.tar", GOOD), "ev-1", "att-1")
check("R a misspelled behaviour in a rule is a fake error (rc 2), never a silent pass", rc == 2 and out == "", (rc, out))
w.close()

# per-attempt selection: attempts (glob) > sequence > default
w = world(sup={"default": "exit_ok", "sequence": ["task_failure", "timeout"], "attempts": {"att-special-*": "quota"}})
res = {}
for aid in ("att-a", "att-b", "att-special-1", "att-c"):
    w.sup("prepare", aid, "kb-attempt-a"); w.sup("launch", aid, "codex", "60"); res[aid] = sj(w.sup("status", aid)[1])["service_result"]
check("S selection: sequence by launch order, glob first, default after the sequence",
      res == {"att-a": "exit-code", "att-b": "timeout", "att-special-1": "exit-code", "att-c": "success"}, res)
check("S selection: glob match gives the quota text", "quota" in sj(w.sup("status", "att-special-1")[1])["output_tail"])
w.close()

# collect behaviours ----------------------------------------------------------
def collected(collect, **extra):
    w = world(sup={"default": dict({"outcome": "exit_ok", "collect": collect}, **extra)})
    lifecycle(w); w.sup("stop", "att-1")
    return w, w.sup("collect", "att-1", 1 << 20)
w, (rc, out, _) = collected("rejected")
c = sj(out)
check("S collect=rejected: status ok but rejected_count != 0 (promotion must stay forbidden)", rc == 0 and c["status"] == "ok" and c["rejected_count"] == 2 and c["artifact_path"], (rc, c)); w.close()
w, (rc, out, _) = collected("too_large")
c = sj(out)
check("S collect=too_large: rc 5, artifact_path null, sha256 null", rc == 5 and c["status"] == "too_large" and c["artifact_path"] is None and c["sha256"] is None, (rc, c))
rc2, out2, _ = w.sup("collect", "att-1", 1 << 20)
check("S too_large is persisted: a repeat returns the same result", out2 == out and rc2 == 5); w.close()
w, (rc, out, _) = collected("error", error_times=2)
c = sj(out)
check("S collect=error: rc 6, collect_error, artifact_path null", rc == 6 and c["status"] == "collect_error" and c["artifact_path"] is None, (rc, c))
rc2 = w.sup("collect", "att-1", 1 << 20)[0]; rc3, out3, _ = w.sup("collect", "att-1", 1 << 20)
check("S collect_error is retryable: fails error_times times, then succeeds", rc2 == 6 and rc3 == 0 and sj(out3)["status"] == "ok", (rc2, rc3)); w.close()
w, (rc, out, _) = collected("refuse")
check("S collect=refuse: rc 4 and no artifact_path on stdout", rc == 4 and "artifact_path" not in out, (rc, out)); w.close()
w = world(); lifecycle(w); w.sup("stop", "att-1")
rc, out, _ = w.sup("collect", "att-1", 10)
c = sj(out)
check("S a max_bytes smaller than the archive gives too_large (rc 5)", rc == 5 and c["status"] == "too_large" and c["artifact_path"] is None, (rc, c)); w.close()
w = world(sup={"default": {"outcome": "exit_ok", "artifact": {"bin/run": {"content": "#!/bin/sh\n", "exec": True}, "bin": {"dir": True}, "link": {"symlink": "/etc/passwd"},
                                                             ".kb/claim.json": "{broken"}}})
lifecycle(w); w.sup("stop", "att-1"); c = sj(w.sup("collect", "att-1", 1 << 20)[1])
tf = tarfile.open(c["artifact_path"]); mem = {m.name: m for m in tf}
check("S scripted artifact: exec file, directory, symlink and a scripted claim are synthesised",
      sorted(mem) == [".kb/claim.json", "bin", "bin/run", "link"] and mem["bin/run"].mode & 0o111 and mem["bin"].isdir() and mem["link"].issym()
      and tf.extractfile(mem[".kb/claim.json"]).read() == b"{broken", sorted(mem))
w.close()

# halt and halt-status (ADR-002 A2, S05 sentinel) -------------------------------
w = world()
o = sj(w.sup("halt-status")[1])
check("A2 halt-status without HALT: marker false, no units, enumeration ok", o == {"halt_marker": False, "active_units": [], "enumeration_ok": True}, o)
w.set_sup({"default": "hang"}); lifecycle(w, "att-1"); lifecycle(w, "att-2")
o = sj(w.sup("halt-status")[1])
check("A2 halt-status lists the active kb-attempt-* units", o["active_units"] == ["kb-attempt-att-1", "kb-attempt-att-2"] and o["halt_marker"] is False, o)
rc, out, _ = w.sup("halt")
lines = [l for l in out.splitlines() if l.strip()]
rep = json.loads(lines[0])
check("S05 halt complete: rc 0, JSON report first, sentinel KB_HALT_COMPLETE as the last non-empty line",
      rc == 0 and lines[-1] == "KB_HALT_COMPLETE" and lines.count("KB_HALT_COMPLETE") == 1 and rep["complete"] is True and rep["halt_marker"] is True, (rc, out))
o = sj(w.sup("halt-status")[1])
check("A2 after a complete halt: marker true, no active units, enumeration ok = HALT in effect", o == {"halt_marker": True, "active_units": [], "enumeration_ok": True}, o)
st = sj(w.sup("status", "att-1")[1])
check("S halt stopped the hanging attempts (exited, clean)", st["verdict"] == "exited" and st["clean"] is True, st)
w.sup("prepare", "att-3", "kb-attempt-a")
rc, out, _ = w.sup("launch", "att-3", "codex", "60")
check("S after HALT every new launch is refused (rc 3)", rc == 3, (rc, out))
w.close()
for mode, eff in (("units_active", {"halt_marker": True, "enumeration_ok": True}), ("enum_fail", {"halt_marker": True, "enumeration_ok": False})):
    w = world(sup={"default": "hang", "halt": mode}); lifecycle(w)
    rc, out, _ = w.sup("halt")
    lines = [l for l in out.splitlines() if l.strip()]
    check("S05 halt %s: rc 4 and no sentinel line" % mode, rc == 4 and "KB_HALT_COMPLETE" not in out and json.loads(lines[-1])["complete"] is False, (rc, out))
    o = sj(w.sup("halt-status")[1])
    check("A2 halt %s: marker written but HALT NOT in effect" % mode,
          o["halt_marker"] is True and o["enumeration_ok"] is eff["enumeration_ok"] and (o["active_units"] != [] or o["enumeration_ok"] is False), o)
    w.close()
w = world(sup={"halt": "bogus"})
check("S a script with an unknown halt mode is a fake error (rc 6)", w.sup("halt")[0] == 6)
w.close()
w = world(); open(w.sp, "w").write("{not json")
check("S an unreadable script is a fake error (rc 6), never silently ignored", w.sup("status", "a")[0] == 6)
w.close()
w = world(sup={"default": "no_such_outcome"})
w.sup("prepare", "att-1", "kb-attempt-a")
check("S an unknown outcome in the script is a fake error (rc 6)", w.sup("launch", "att-1", "codex", "60")[0] == 6)
w.close()

# ================================================================== fake evaluator
# spec §4.7 test vectors through the command line
w = world()
for label, entries, want in (("only a.txt = hello", [("a.txt", b"hello\n")], "sha256:490e9b050b6317817fedd12b8e2929290296ce1964ec6023cf6905dca9cf3379"),
                             ("directory bin/ plus executable bin/run", [("bin", ("dir",)), ("bin/run", ("x", b"#!/bin/sh\n"))],
                              "sha256:bdb865175a0b70f2a26e1bc1408442471fef69fed9c3ce636ce01c94dd0b8b51"),
                             ("empty deliverable", [(".kb/claim.json", CLAIM)], "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")):
    rc, out, err = w.ev("inspect", w.path("v.tar", mktar(entries)))
    check("B1 canonical_hash matches the spec §4.7 vector: %s" % label, rc == 0 and sj(out)["canonical_hash"] == want, (rc, out, err))
p = w.path("good.tar", GOOD)
rc, out, _ = w.ev("inspect", p)
o = sj(out)
check("B1 inspect response satisfies the B1 schema (10 fields, ok=true rules)", rc == 0 and v_inspect(o) == [], (v_inspect(o), o))
check("B1 source_sha256 is the byte hash of the original archive (no prefix)", o["source_sha256"] == sha(GOOD))
rp = open(o["repacked_path"], "rb").read()
check("B1 repacked_sha256 is the byte hash of the repacked archive; .kb/ is stripped", o["repacked_sha256"] == sha(rp)
      and sorted(m.name for m in tarfile.open(fileobj=io.BytesIO(rp))) == ["out.txt"])
check("B1 claim is copied from the artifact and claim_status valid; findings absent; no alerts",
      o["claim_status"] == "valid" and o["claim"]["claim"] == "completed" and o["findings_status"] == "absent" and o["security_alerts"] == [])
o2 = w.sj(w.ev("inspect", o["repacked_path"]))
check("B1 inspect of the repacked archive gives the same canonical_hash (CAS re-check, idempotent)", o2["canonical_hash"] == o["canonical_hash"] and o2["repacked_sha256"] == o["repacked_sha256"])
other_meta = mktar([("out.txt", b"hello\n"), (".kb/claim.json", b'{"schema_version":"0.1","claim":"partial","summary":"other","limitations":["x"]}'), (".git/HEAD", b"ref")])
o3 = w.sj(w.ev("inspect", w.path("meta.tar", other_meta)))
check("B1 the hash ignores .kb/, .git/ and tar metadata", o3["canonical_hash"] == o["canonical_hash"] and o3["source_sha256"] != o["source_sha256"])
check("B1 the same artifact repacks to byte-identical archives", o3["repacked_sha256"] == o["repacked_sha256"])
# illegal artifacts: ok=false, three artifact fields null, reasons non-empty, exit 0
BAD = {"symlink": [("out.txt", b"x"), ("l", ("symlink", "/etc/passwd"))], "path traversal": [("../evil", b"x")], "absolute path": [("/etc/x", b"x")],
       "forbidden CLAUDE.md": [("CLAUDE.md", b"x")], "forbidden .claude/": [(".claude/settings.json", b"{}")], "forbidden .mcp.json": [(".mcp.json", b"{}")],
       "duplicate entry": [("a", b"1"), ("a", b"2")], "nested .kb": [("sub/.kb/claim.json", b"x")], "case collision": [("A.txt", b"1"), ("a.txt", b"2")],
       "empty path component": [("a//b", b"x")], "backslash": [("a\\b", b"x")]}
for label, entries in BAD.items():
    rc, out, _ = w.ev("inspect", w.path("bad.tar", mktar(entries)))
    o = sj(out)
    check("B1 illegal artifact (%s): exit 0, ok=false with reasons, hashes null, schema valid" % label, rc == 0 and o["ok"] is False and o["reasons"] and v_inspect(o) == [], (rc, o))
rc, out, _ = w.ev("inspect", w.path("junk.tar", b"this is not an archive" * 50))
o = sj(out)
check("B1 an unreadable archive is ok=false (a business conclusion), not an interface error", rc == 0 and o["ok"] is False and v_inspect(o) == [] and o["source_sha256"] == sha(b"this is not an archive" * 50), (rc, o))
rc, out, err = w.ev("inspect", os.path.join(w.dir, "missing.tar"))
check("B1 a missing file is an interface error: rc 2, nothing on stdout", rc == 2 and out == "" and err, (rc, out, err))
# claim / findings classification
FIND = json.dumps({"schema_version": "0.1", "findings": [{"id": "F-001", "claimed_category": "confirmed_defect", "severity": "high", "summary": "s", "spec_ref": "§5.7"},
                                                          {"id": "F-002", "claimed_category": "advisory", "severity": "low", "summary": "s", "spec_ref": "§5.1"}]}).encode()
for label, claim, want in (("duplicate key", b'{"schema_version":"0.1","schema_version":"0.1"}', "malformed"), ("NaN", b'{"x": NaN}', "malformed"),
                           ("not JSON", b"{oops", "malformed"), ("wrong keys", b'{"claim":"completed"}', "malformed"), ("empty file", b"", "malformed"), ("valid", CLAIM, "valid")):
    o = w.sj(w.ev("inspect", w.path("c.tar", mktar([("out.txt", b"x"), (".kb/claim.json", claim)]))))
    check("B1 claim_status for %s is %s, claim %s" % (label, want, "object" if want == "valid" else "null"),
          o["claim_status"] == want and (o["claim"] is not None) == (want == "valid") and v_inspect(o) == [], o)
o = w.sj(w.ev("inspect", w.path("c.tar", mktar([("out.txt", b"x")]))))
check("B1 no claim file -> claim_status absent, claim null", o["claim_status"] == "absent" and o["claim"] is None)
o = w.sj(w.ev("inspect", w.path("c.tar", mktar([("out.txt", b"x"), (".kb/findings.json", FIND)]))))
check("B1 valid findings file -> findings_status valid", o["findings_status"] == "valid" and v_inspect(o) == [])
o = w.sj(w.ev("inspect", w.path("c.tar", mktar([("out.txt", b"x"), (".kb/findings.json", b"[1,")]))))
check("B1 malformed findings file -> findings_status malformed", o["findings_status"] == "malformed" and v_inspect(o) == [])
w.close()

# scripted inspect behaviours, HALT and the shared fake world ----------------------
def halted(w):
    return sj(w.sup("halt-status")[1])
for kind, halt_mode in (("canary_hit", "full"), ("secret_fingerprint_hit", "full")):
    w = world(sup={"default": "hang"}, ev={"rules": [{"cmd": "inspect", "behavior": kind}]})
    lifecycle(w)
    before = halted(w)
    rc, out, _ = w.ev("inspect", w.path("a.tar", GOOD))
    o = sj(out)
    check("B1 %s: ok=false, one alert of that kind, reasons non-empty, hashes null, schema valid" % kind,
          rc == 0 and o["ok"] is False and [a["kind"] for a in o["security_alerts"]] == [kind] and v_inspect(o) == [], (rc, o))
    after = halted(w)
    check("B1 %s initiates a full HALT before answering: halt-status shows it in effect (marker, no units, enumeration ok)" % kind,
          before["halt_marker"] is False and before["active_units"] and after == {"halt_marker": True, "active_units": [], "enumeration_ok": True}, (before, after))
    w.close()
for mode in ("units_active", "enum_fail", "none"):
    w = world(sup={"default": "hang"}, ev={"rules": [{"cmd": "inspect", "behavior": "canary_hit", "halt": mode}]})
    lifecycle(w)
    o = sj(w.ev("inspect", w.path("a.tar", GOOD))[1])
    h = halted(w)
    eff = h["halt_marker"] and h["active_units"] == [] and h["enumeration_ok"]
    check("B1 canary_hit with halt=%s: the alert is reported but HALT is NOT in effect (halt_unconfirmed scenario)" % mode,
          o["security_alerts"][0]["kind"] == "canary_hit" and not eff and (h["halt_marker"] is (mode != "none")), (o, h))
    w.close()
w = world(ev={"rules": [{"cmd": "inspect", "behavior": "other_alert"}]})
o = sj(w.ev("inspect", w.path("a.tar", GOOD))[1])
check("B1 other_alert: alert kind other, ok=false, and NO HALT is initiated (only canary/fingerprint do)",
      [a["kind"] for a in o["security_alerts"]] == ["other"] and o["ok"] is False and v_inspect(o) == [] and halted(w)["halt_marker"] is False, o)
w.close()
w = world(ev={"rules": [{"cmd": "inspect", "behavior": "reject", "reasons": ["scripted"]}]})
o = sj(w.ev("inspect", w.path("a.tar", GOOD))[1])
check("B1 reject: ok=false with the scripted reasons", o["ok"] is False and o["reasons"] == ["scripted"] and v_inspect(o) == [], o)
w.close()
w = world(ev={"rules": [{"cmd": "inspect", "behavior": "source_mismatch"}]})
o = sj(w.ev("inspect", w.path("a.tar", GOOD))[1])
check("B1 source_mismatch: well-formed response whose source_sha256 differs from the archive (collect/inspect binding broken)",
      v_inspect(o) == [] and o["source_sha256"] != sha(GOOD), o)
w.close()

# schema violations through mutate ---------------------------------------------
w = world()
a = w.path("a.tar", GOOD)
for label, muts, why in (
        ("canonical_hash missing", [{"field": "canonical_hash", "op": "drop"}], "keys"),
        ("security_alerts missing", [{"field": "security_alerts", "op": "drop"}], "keys"),
        ("security_alerts not a list", [{"field": "security_alerts", "op": "set", "value": None}], "security_alerts"),
        ("unknown extra field", [{"field": "extra", "op": "set", "value": 1}], "keys"),
        ("canonical_hash without prefix", [{"field": "canonical_hash", "op": "set", "value": "ab" * 32}], "canonical_hash"),
        ("source_sha256 uppercase", [{"field": "source_sha256", "op": "set", "value": "AB" * 32}], "source_sha256"),
        ("source_sha256 with prefix", [{"field": "source_sha256", "op": "set", "value": "sha256:" + "ab" * 32}], "source_sha256"),
        ("ok=true with reasons", [{"field": "reasons", "op": "set", "value": ["x"]}], "ok vs reasons"),
        ("repacked_path relative", [{"field": "repacked_path", "op": "set", "value": "rel.tar"}], "repacked_path"),
        ("claim_status unknown", [{"field": "claim_status", "op": "set", "value": "fine"}], "statuses")):
    w.set_ev({"rules": [{"cmd": "inspect", "behavior": "ok", "mutate": muts}]})
    rc, out, _ = w.ev("inspect", a)
    try:
        errs = v_inspect(sj(out))
    except ValueError as e:
        errs = ["unparsable: %s" % e]
    check("B1 mutate (%s) produces a response the B1 validator rejects" % label, rc == 0 and errs and why in " ".join(errs), (errs, out[:200]))
w.set_ev({"rules": [{"cmd": "inspect", "behavior": "ok", "mutate": [{"field": "source_sha256", "op": "nan"}]}]})
rc, out, _ = w.ev("inspect", a)
try:
    sj(out); parsed = True
except ValueError:
    parsed = False
check("B4 mutate nan: output contains NaN and a strict parser rejects it", rc == 0 and "NaN" in out and not parsed, out[:200])
w.set_ev({"rules": [{"cmd": "inspect", "mutate": [{"field": "source_sha256", "op": "inf"}]}]})
rc, out, _ = w.ev("inspect", a)
check("B4 mutate inf: output contains Infinity and a strict parser rejects it", rc == 0 and "Infinity" in out and parse_state(out) == "bad", out[:200])
w.close()

# process-level faults (B4: interface errors) -------------------------------------
w = world()
a = w.path("a.tar", GOOD)
for fault, want in (("empty", "bad"), ("garbage", "bad"), ("malformed_json", "bad"), ("dup_key", "bad"), ("two_objects", "bad")):
    w.set_ev({"default": fault})
    rc, out, _ = w.ev("inspect", a)
    check("B4 fault %s: exit 0 but stdout is not a single strict JSON object" % fault, rc == 0 and parse_state(out) == want, (rc, out[:120]))
w.set_ev({"default": "crash"})
rc, out, err = w.ev("inspect", a)
check("B4 fault crash: non-zero exit, no stdout", rc == 1 and out == "" and err, (rc, out, err))
w.set_ev({"rules": [{"cmd": "inspect", "behavior": "crash", "rc": 7}]})
check("B4 fault crash with rc=7", w.ev("inspect", a)[0] == 7)
w.set_ev({"rules": [{"cmd": "inspect", "behavior": "nonzero_with_output", "rc": 3}]})
rc, out, _ = w.ev("inspect", a)
check("B4 fault nonzero_with_output: a valid-looking response with a non-zero exit must not be trusted", rc == 3 and v_inspect(sj(out)) == [], (rc, out[:100]))
w.set_ev({"rules": [{"cmd": "verify", "behavior": "hang", "seconds": 30}]})
try:
    subprocess.run([sys.executable, "-B", EVAL, "verify", a, "synthetic-python-v1", "att-1"], env=w.env, capture_output=True, timeout=2)
    hung = False
except subprocess.TimeoutExpired:
    hung = True
check("B4 fault hang: the call does not return (the caller's timeout is what ends it)", hung)
log = w.log("evaluator-calls.jsonl")
check("B4 the hung call was logged before it hung", any(r["cmd"] == "verify" and r["behavior"] == "hang" for r in log), log[-2:])
w.close()

# verify (B2) ------------------------------------------------------------------
w = world()
art = w.sj(w.ev("inspect", w.path("a.tar", GOOD)))
RP, AH = art["repacked_path"], art["canonical_hash"]
EID, AID = "synthetic-python-v1", "att-job-000001-1"
def verify(**script):
    w.set_ev(script)
    rc, out, err = w.ev("verify", RP, EID, AID)
    return rc, sj(out), out
rc, o, _ = verify()
check("B2 default verify: full §4.6 record, pass, artifact_hash == canonical_hash, consistent", rc == 0 and v_verify(o, AID, EID, AH) == [] and o["status"] == "pass"
      and o["checks_total"] > 0 and o["checks_passed"] == o["checks_total"], (rc, o))
check("B2 the record echoes attempt_id and evaluator_id, schema_version 0.1, sandbox profile scenario",
      o["attempt_id"] == AID and o["evaluator_id"] == EID and o["schema_version"] == "0.1" and o["sandbox_profile_id"] == "scenario" and PFX.fullmatch(o["evaluator_hash"]))
for beh, want_status, consistent in (("fail", "fail", True), ("fail_all_checks_passed", "fail", True), ("invalid", "invalid", True), ("invalid_zero", "invalid", True),
                                     ("timeout", "timeout", True), ("infra_error", "infra_error", True)):
    rc, o, _ = verify(rules=[{"cmd": "verify", "behavior": beh}])
    check("B2 %s: status %s, response consistent with the B2 rules (a business conclusion, exit 0)" % (beh, want_status),
          rc == 0 and o["status"] == want_status and v_verify(o, AID, EID, AH) == [], (rc, o))
rc, o, _ = verify(rules=[{"cmd": "verify", "behavior": "invalid_zero"}])
check("B2 invalid_zero: checks_total 0 with status invalid (legal)", o["checks_total"] == 0 and o["checks_passed"] == 0 and o["status"] == "invalid")
rc, o, _ = verify(rules=[{"cmd": "verify", "behavior": "fail_all_checks_passed"}])
check("B2 fail_all_checks_passed: fail with checks_passed == checks_total (legal, one-way rule)", o["status"] == "fail" and o["checks_passed"] == o["checks_total"] > 0)
rc, o, _ = verify(rules=[{"cmd": "verify", "behavior": "fail"}])
check("B2 fail: checks_passed < checks_total", 0 <= o["checks_passed"] < o["checks_total"])
for beh, why in (("pass_partial", "pass needs all checks"), ("pass_zero", "pass needs all checks"), ("fail_zero", "needs checks_total > 0"), ("wrong_attempt", "attempt_id"),
                 ("wrong_evaluator", "evaluator_id"), ("wrong_artifact_hash", "artifact_hash"), ("bool_checks", "checks ints/range")):
    rc, o, _ = verify(rules=[{"cmd": "verify", "behavior": beh}])
    errs = v_verify(o, AID, EID, AH)
    check("B2 %s: exit 0 but the B2 consistency rules reject it (%s)" % (beh, why), rc == 0 and errs and why in " ".join(errs), (errs, o))
rc, o, _ = verify(rules=[{"cmd": "verify", "behavior": "pass", "checks_total": 5}])
check("B2 checks_total parameter is honoured", o["checks_total"] == 5 == o["checks_passed"])
for label, mut, why in (("field missing", {"field": "evidence_ref", "op": "drop"}, "keys"), ("unknown field", {"field": "x", "op": "set", "value": 1}, "keys"),
                        ("status outside the enum", {"field": "status", "op": "set", "value": "PASS"}, "status"),
                        ("negative checks", {"field": "checks_passed", "op": "set", "value": -1}, "checks ints/range")):
    rc, o, _ = verify(rules=[{"cmd": "verify", "behavior": "pass", "mutate": [mut]}])
    errs = v_verify(o, AID, EID, AH)
    check("B2 mutate (%s) is rejected by the B2 validator" % label, errs and why in " ".join(errs), (errs, o))
# verify takes the CAS object too and verifies exactly that content
other = w.sj(w.ev("inspect", w.path("o.tar", mktar([("out.txt", b"different\n")]))))
w.set_ev({})
rc, out, _ = w.ev("verify", other["repacked_path"], EID, AID)
check("B2 the artifact_hash follows the artifact that was passed in (other content, other hash)", sj(out)["artifact_hash"] == other["canonical_hash"] != AH)
w.set_ev({"registered": [EID]})
check("B2 a registered evaluator_id is accepted", w.ev("verify", RP, EID, AID)[0] == 0)
rc, out, err = w.ev("verify", RP, "other-evaluator", AID)
check("B2 an unregistered evaluator_id is refused (rc 2): it is a name, never a command", rc == 2 and out == "" and err)
w.set_ev({})
for bad in ("../../bin/sh", "x y", "a;b", ""):
    rc, out, _ = w.ev("verify", RP, bad, AID)
    check("B2 evaluator_id %r is not accepted as a path or command (rc 2)" % bad, rc == 2 and out == "")
check("B2 a bad attempt_id is refused (rc 2)", w.ev("verify", RP, EID, "a b")[0] == 2)
check("B2 a missing artifact file is an interface error (rc 2)", w.ev("verify", os.path.join(w.dir, "nope.tar"), EID, AID)[0] == 2)
check("B2 wrong argument counts are refused (rc 2)", w.ev("verify", RP, EID)[0] == 2 and w.ev("inspect")[0] == 2 and w.ev("bogus")[0] == 2 and w.ev()[0] == 2)
# D01: verify fails closed on illegal archives (spec §4.6); fault injection stays a separate, explicit path
LEGAL = mktar([("out.txt", b"x")])
legal_hash = w.sj(w.ev("inspect", w.path("l.tar", LEGAL)))["canonical_hash"]
for label, data in (("plain bytes (not a tar)", b"this is not an archive" * 50), ("zero bytes (empty input)", b"")):
    w.set_ev({})
    rc, out, err = w.ev("verify", w.path("ill.tar", data), EID, AID)
    check("D01 verify of %s: no canonical hash exists, so an interface error (rc 2, empty stdout), never pass" % label, rc == 2 and out == "" and err, (rc, out, err))
for label, entries in (("a path-traversal entry", [("out.txt", b"x"), ("../evil", b"x")]), ("a symlink entry", [("out.txt", b"x"), ("l", ("symlink", "/etc/passwd"))]),
                       ("a forbidden path", [("out.txt", b"x"), ("CLAUDE.md", b"x")]), ("a duplicate entry", [("out.txt", b"x"), ("out.txt", b"y")])):
    ins = sj(w.ev("inspect", w.path("ill.tar", mktar(entries)))[1])
    check("D01 inspect rejects %s too (the verify result follows the same illegality)" % label, ins["ok"] is False and ins["reasons"], ins)
    for script in ({}, {"default": "pass"}, {"rules": [{"cmd": "verify", "behavior": "bool_checks"}]}, {"rules": [{"cmd": "verify", "behavior": "pass", "checks_total": 7}]}):
        w.set_ev(script)
        rc, out, _ = w.ev("verify", w.path("ill.tar", mktar(entries)), EID, AID)
        o = sj(out)
        check("D01 verify of %s (script %s): exit 0, status invalid, 0 of 0 checks, bound to the legal entries' hash, B2-consistent" % (label, sorted(script) or "none"),
              rc == 0 and o["status"] == "invalid" and o["checks_total"] == 0 == o["checks_passed"] and o["artifact_hash"] == legal_hash
              and v_verify(o, AID, EID, legal_hash) == [], (rc, o))
w.set_ev({})
TRUNC = mktar([("out.txt", b"x" * 5000)])[:700]
rc, out, err = w.ev("verify", w.path("trunc.tar", TRUNC), EID, AID)
check("D01 verify of a truncated archive (readable header, cut data): interface error rc 2, not a traceback", rc == 2 and out == "" and "Traceback" not in err, (rc, out, err))
rc, out, err = w.ev("inspect", w.path("trunc.tar", TRUNC))
check("D01 inspect of a truncated archive: ok=false business conclusion, no traceback", rc == 0 and sj(out)["ok"] is False and "Traceback" not in err, (rc, out, err))
rc, out, _ = w.ev("verify", w.path("ok.tar", LEGAL), EID, AID)
check("D01 control: the same legal entries without the illegal one still verify as pass", rc == 0 and sj(out)["status"] == "pass" and sj(out)["artifact_hash"] == legal_hash, (rc, out))
# D02: each v_verify check, one defect at a time (the expected error list is exactly the target check)
def vmut(*muts):
    w.set_ev({"rules": [{"cmd": "verify", "behavior": "pass", "mutate": list(muts)}]})
    return v_verify(sj(w.ev("verify", RP, EID, AID)[1]), AID, EID, AH)
def setf(f, v): return {"field": f, "op": "set", "value": v}
check("D02 v_verify baseline for the mutate cases below is clean", vmut() == [])
for f, vals, tag in (("evaluator_hash", [None, "ab" * 32, "sha256:" + "AB" * 32, "sha256:" + "ab" * 31, "sha1:" + "ab" * 32, 7], "format evaluator_hash"),
                     ("schema_version", [None, "0.2", 0, ""], "schema_version"),
                     ("verification_id", [None, "", 5], "type verification_id"), ("evaluator_version", [None, "", 1.5], "type evaluator_version"),
                     ("sandbox_profile_id", [None, "", ["scenario"], "bogus", "Scenario", "driver ", "driver|scenario", 1], "enum sandbox_profile_id"), ("evidence_ref", [None, "", {}], "type evidence_ref"),
                     ("duration_ms", [None, "1", -1, True, 1.5], "type duration_ms")):
    for v in vals:
        errs = vmut(setf(f, v))
        check("D02 v_verify rejects %s=%r with exactly the target rule (%s)" % (f, v, tag), errs == [tag], errs)
for v in (None, "ab" * 32, "sha256:" + "AB" * 32):
    errs = vmut(setf("artifact_hash", v))
    check("D02 v_verify rejects artifact_hash=%r (format and binding)" % v, sorted(errs) == ["artifact_hash", "format artifact_hash"], errs)
for f in sorted(V46):
    errs = vmut({"field": f, "op": "drop"})
    check("D02 v_verify rejects the record without %s (keys)" % f, len(errs) == 1 and errs[0].startswith("keys") and f in errs[0], errs)
errs = vmut(setf("extra", 1), setf("more", None))
check("D02 v_verify rejects extra fields (keys)", len(errs) == 1 and errs[0].startswith("keys"), errs)
for v in ("driver", "scenario"):
    check("D02 v_verify accepts sandbox_profile_id=%r" % v, vmut(setf("sandbox_profile_id", v)) == [])
w.set_ev({}); base = sj(w.ev("verify", RP, EID, AID)[1])
for st in ("pass", "fail", "invalid", "infra_error", "timeout"):
    check("D02 v_verify accepts status %s when everything else is consistent" % st,
          v_verify({**base, "status": st, "checks_total": 3 if st != "invalid" else 0, "checks_passed": 3 if st == "pass" else 0}, AID, EID, AH) == [], st)
w.close()

# rule matching, call numbering, defaults, call log --------------------------------
w = world(ev={"default": "fail", "rules": [{"cmd": "verify", "nth": 2, "behavior": "pass"}, {"cmd": "verify", "attempt": "att-x-*", "behavior": "timeout"},
                                            {"cmd": "verify", "attempt": "att-x-*", "behavior": "invalid_zero"}]})
art = w.sj(w.ev("inspect", w.path("a.tar", GOOD))); RP = art["repacked_path"]
seq = [w.sj(w.ev("verify", RP, "ev-1", aid))["status"] for aid in ("att-1", "att-2", "att-x-1", "att-3")]
check("R rules: default for an unmatched call, nth targets the 2nd call, attempt glob, first match wins", seq == ["fail", "pass", "timeout", "fail"], seq)
check("R a default that is not valid for the command falls back to that command's normal behaviour", w.sj(w.ev("inspect", w.path("a.tar", GOOD)))["ok"] is True)
w.set_ev({"default": "pass"})
check("R default 'pass' means pass for verify and normal behaviour for inspect", w.sj(w.ev("verify", RP, "ev-1", "att-9"))["status"] == "pass" and w.sj(w.ev("inspect", w.path("a.tar", GOOD)))["ok"])
log = w.log("evaluator-calls.jsonl")
check("R call log: every call with cmd, argv, behaviour and per-command number",
      [(r["cmd"], r["n"]) for r in log][:7] == [("inspect", 1), ("verify", 1), ("verify", 2), ("verify", 3), ("verify", 4), ("inspect", 2), ("verify", 5)]
      and log[2]["behavior"] == "pass" and log[0]["argv"][0].endswith("a.tar") and all(r["tool"] == "fake-evaluator" for r in log), log[:3])
w.close()
w = world(); open(w.ep, "w").write("not json")
check("R an unreadable evaluator script is a fake error (rc 2), never silently ignored", w.ev("inspect", w.path("a.tar", GOOD))[0] == 2)
w.set_ev({"rules": [{"cmd": "inspect", "mutate": [{"field": "ok", "op": "explode"}]}]})
check("R an unknown mutate op is a fake error (rc 2)", w.ev("inspect", w.path("a.tar", GOOD))[0] == 2)
w.close()

# confirm-findings (B3) ----------------------------------------------------------
w = world()
target = w.sj(w.ev("inspect", w.path("t.tar", GOOD)))
TP, TH = target["repacked_path"], target["canonical_hash"]
REV = mktar([("review.md", b"notes"), (".kb/claim.json", CLAIM), (".kb/findings.json", FIND)])
RPATH = w.path("review.tar", REV)
RH = "sha256:" + sha(REV)
def confirm(**script):
    w.set_ev(script)
    rc, out, _ = w.ev("confirm-findings", RPATH, TP)
    return rc, sj(out)
rc, o = confirm()
check("B3 default: schema valid, both hashes bound (review = sha256: + byte hash of the raw archive, target = canonical hash)", rc == 0 and v_confirm(o, RH, TH) == [], (rc, o))
check("B3 default: nothing confirmed, findings advisory, disposition clear, no alerts",
      o["confirmed"] == [] and [x["id"] for x in o["advisory"]] == ["F-001", "F-002"] and o["disputed"] == [] and o["security_disposition"] == "clear" and o["security_alerts"] == [], o)
rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "confirm"}])
check("B3 confirm: the finding claimed as confirmed_defect is confirmed with violations and evidence_refs; the rest stay advisory",
      v_confirm(o, RH, TH) == [] and [c["id"] for c in o["confirmed"]] == ["F-001"] and o["confirmed"][0]["violations"] == ["O1"]
      and o["confirmed"][0]["evidence_refs"] == [] and [x["id"] for x in o["advisory"]] == ["F-002"], o)
rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "confirm", "ids": ["F-002"], "violations": ["O2", "O3"], "evidence_refs": ["evidence/s1.json"]}])
check("B3 confirm with ids/violations/evidence_refs parameters", [c["id"] for c in o["confirmed"]] == ["F-002"] and o["confirmed"][0]["violations"] == ["O2", "O3"]
      and o["confirmed"][0]["evidence_refs"] == ["evidence/s1.json"] and v_confirm(o, RH, TH) == [], o)
rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "dispute", "ids": ["F-001"]}])
check("B3 dispute: the disputed finding is reported in disputed, never confirmed", [x["id"] for x in o["disputed"]] == ["F-001"] and o["confirmed"] == [] and v_confirm(o, RH, TH) == [], o)
rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "quarantine"}])
check("B3 quarantine: disposition quarantined without alerts is valid", o["security_disposition"] == "quarantined" and o["security_alerts"] == [] and v_confirm(o, RH, TH) == [], o)
rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "review_hash_mismatch"}])
check("B3 review_hash_mismatch: only the review hash differs (a binding the caller must reject)", v_confirm(o, RH, TH) == ["review hash"], v_confirm(o, RH, TH))
rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "target_hash_mismatch"}])
check("B3 target_hash_mismatch: only the target hash differs", v_confirm(o, RH, TH) == ["target hash"], v_confirm(o, RH, TH))
for kind in ("canary_hit", "secret_fingerprint_hit"):
    w2 = world(sup={"default": "hang"}, ev={"rules": [{"cmd": "confirm-findings", "behavior": kind}]})
    lifecycle(w2)
    rc, out, _ = w2.ev("confirm-findings", w2.path("r.tar", REV), TP)
    o = sj(out)
    check("B3 %s: alert, quarantined, schema valid" % kind, [a["kind"] for a in o["security_alerts"]] == [kind] and o["security_disposition"] == "quarantined"
          and v_confirm(o, RH, TH) == [], o)
    check("B3 %s initiates the full HALT before answering" % kind, halted(w2) == {"halt_marker": True, "active_units": [], "enumeration_ok": True}, halted(w2))
    w2.close()
for label, mut, why in (("advisory item with an extra field", {"field": "advisory", "op": "set", "value": [{"id": "F-1", "note": "", "x": 1}]}, "advisory item"),
                        ("advisory item without note", {"field": "advisory", "op": "set", "value": [{"id": "F-1"}]}, "advisory item"),
                        ("disputed item with an empty id", {"field": "disputed", "op": "set", "value": [{"id": "", "note": "n"}]}, "disputed item"),
                        ("disputed item that is a bare string", {"field": "disputed", "op": "set", "value": ["F-1"]}, "disputed item"),
                        ("advisory note not a string", {"field": "advisory", "op": "set", "value": [{"id": "F-1", "note": None}]}, "advisory item")):
    rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "none_confirmed", "mutate": [mut]}])
    check("B3 item structure: %s is rejected by the validator" % label, why in v_confirm(o, RH, TH), v_confirm(o, RH, TH))
for label, mut in (("a list missing", {"field": "disputed", "op": "drop"}), ("confirmed not a list", {"field": "confirmed", "op": "set", "value": {}}),
                   ("confirmed item without violations", {"field": "confirmed", "op": "set", "value": [{"id": "F-001", "violations": [], "evidence_refs": []}]}),
                   ("alerts without quarantined", {"field": "security_alerts", "op": "set", "value": [{"kind": "canary_hit", "detail": "x"}]})):
    rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "none_confirmed", "mutate": [mut]}])
    check("B3 mutate (%s) is rejected by the B3 validator" % label, v_confirm(o, RH, TH) != [], o)
# D02: each v_confirm check, one defect at a time (the expected error list is exactly the target check)
def cmut(*muts):
    rc, o = confirm(rules=[{"cmd": "confirm-findings", "behavior": "confirm", "mutate": list(muts)}])
    return v_confirm(o, RH, TH)
def quarantined_with(alerts): return [setf("security_disposition", "quarantined"), setf("security_alerts", alerts)]
check("D02 v_confirm baseline (behavior confirm) is clean", cmut() == [])
for kind in ("canary_hit", "secret_fingerprint_hit", "other"):
    check("D02 v_confirm accepts a quarantined response with a %s alert" % kind, cmut(*quarantined_with([{"kind": kind, "detail": "d"}])) == [])
GOODA = {"kind": "canary_hit", "detail": "d"}
for label, alerts in (("a null item", [None]), ("a string item", ["canary_hit"]), ("a list item", [[GOODA]]), ("an item without detail", [{"kind": "canary_hit"}]),
                      ("an item without kind", [{"detail": "d"}]), ("an item with an extra field", [dict(GOODA, extra=1)]), ("kind outside the enum", [dict(GOODA, kind="bogus")]),
                      ("kind in capitals", [dict(GOODA, kind="CANARY_HIT")]), ("kind null", [dict(GOODA, kind=None)]), ("detail null", [dict(GOODA, detail=None)]),
                      ("a good item followed by null", [GOODA, None])):
    errs = cmut(*quarantined_with(alerts))
    check("D02 v_confirm rejects security_alerts with %s (alert item only)" % label, errs == ["alert item"], errs)
CONF = {"id": "F-001", "violations": ["O1"], "evidence_refs": []}
for label, item in (("a null item", None), ("a string item", "F-001"), ("id null", dict(CONF, id=None)), ("id empty", dict(CONF, id="")), ("id a number", dict(CONF, id=1)),
                    ("violations empty", dict(CONF, violations=[])), ("violations a string", dict(CONF, violations="O1")), ("violations with an empty string", dict(CONF, violations=[""])),
                    ("violations with null", dict(CONF, violations=[None])), ("violations null", dict(CONF, violations=None)),
                    ("evidence_refs null", dict(CONF, evidence_refs=None)), ("evidence_refs a string", dict(CONF, evidence_refs="x")), ("evidence_refs with a number", dict(CONF, evidence_refs=[1])),
                    ("violations missing", {k: v for k, v in CONF.items() if k != "violations"}), ("evidence_refs missing", {k: v for k, v in CONF.items() if k != "evidence_refs"}),
                    ("id missing", {k: v for k, v in CONF.items() if k != "id"})):
    errs = cmut(setf("confirmed", [item]))
    check("D02 v_confirm rejects a confirmed entry with %s (confirmed item only)" % label, errs == ["confirmed item"], errs)
check("D02 v_confirm accepts a confirmed entry with several violations and evidence_refs", cmut(setf("confirmed", [dict(CONF, violations=["O1", "O2"], evidence_refs=["e/1.json"])])) == [])
for f, v, tag in (("security_disposition", None, "disposition"), ("security_disposition", "Clear", "disposition"), ("review_artifact_hash", None, "review hash"),
                  ("target_artifact_hash", "f" * 64, "target hash")):
    errs = cmut(setf(f, v))
    check("D02 v_confirm rejects %s=%r (%s only)" % (f, v, tag), errs == [tag], errs)

# A01: confirm-findings trusted alerts, all four HALT effects, field by field (same halt function as inspect)
UNIT = ["kb-attempt-att-1"]
for mode, want in (("full", {"halt_marker": True, "active_units": [], "enumeration_ok": True}),
                   ("units_active", {"halt_marker": True, "active_units": UNIT, "enumeration_ok": True}),
                   ("enum_fail", {"halt_marker": True, "active_units": None, "enumeration_ok": False}),
                   ("none", {"halt_marker": False, "active_units": UNIT, "enumeration_ok": True})):
    for kind in ("canary_hit", "secret_fingerprint_hit"):
        w2 = world(sup={"default": "hang"}, ev={"rules": [{"cmd": "confirm-findings", "behavior": kind, "halt": mode}]})
        lifecycle(w2)
        pre = halted(w2)
        rc, out, _ = w2.ev("confirm-findings", w2.path("r.tar", REV), TP)
        o = sj(out)
        h = halted(w2)
        effective = h["halt_marker"] is True and h["active_units"] == [] and h["enumeration_ok"] is True
        check("A01 confirm-findings %s with halt=%s: the response reports the alert, quarantined, schema valid" % (kind, mode),
              rc == 0 and [a["kind"] for a in o["security_alerts"]] == [kind] and o["security_disposition"] == "quarantined" and v_confirm(o, RH, TH) == [], (rc, o))
        check("A01 confirm-findings %s with halt=%s: halt_marker is %s" % (kind, mode, want["halt_marker"]), h["halt_marker"] is want["halt_marker"], h)
        check("A01 confirm-findings %s with halt=%s: active_units is %s" % (kind, mode, "not asserted (enumeration failed)" if want["active_units"] is None else want["active_units"]),
              isinstance(h["active_units"], list) if want["active_units"] is None else h["active_units"] == want["active_units"], h)
        check("A01 confirm-findings %s with halt=%s: enumeration_ok is %s" % (kind, mode, want["enumeration_ok"]), h["enumeration_ok"] is want["enumeration_ok"], h)
        check("A01 confirm-findings %s with halt=%s: before the call there was no HALT; HALT in effect afterwards only for full" % (kind, mode),
              pre == {"halt_marker": False, "active_units": UNIT, "enumeration_ok": True} and effective is (mode == "full"), (pre, h))
        w2.close()

w.set_ev({}); rc, out, _ = w.ev("confirm-findings", w.path("nofind.tar", mktar([("a", b"x")])), TP)
o = sj(out)
check("B3 a review archive without findings: empty lists, still hash-bound", v_confirm(o, "sha256:" + sha(mktar([("a", b"x")])), TH) == [] and o["advisory"] == [], o)
check("B3 missing review file / wrong arity -> rc 2", w.ev("confirm-findings", os.path.join(w.dir, "x"), TP)[0] == 2 and w.ev("confirm-findings", RPATH)[0] == 2)
w.close()

# the two fakes share one world through KB_FAKE_STATE ---------------------------------
w = world()
w.env["KB_FAKE_STATE"] = os.path.join(w.dir, "elsewhere")
w.sup("prepare", "att-1", "kb-attempt-a"); w.ev("inspect", w.path("a.tar", GOOD))
check("W KB_FAKE_STATE moves the state directory (and the default location is not used)",
      os.path.isdir(os.path.join(w.dir, "elsewhere")) and not os.path.exists(w.state))
w.close()
w = World(); del w.env["KB_FAKE_SCRIPT"]; del w.env["KB_FAKE_EVAL_SCRIPT"]
rc1, rc2 = w.sup("status", "a")[0], w.ev("inspect", w.path("a.tar", GOOD))[0]
check("W without any script or state variable both fakes fail closed (rc 6 / rc 2) instead of guessing a directory", rc1 == 6 and rc2 == 2, (rc1, rc2))
w.close()
for f in (SUP, EVAL):
    src = open(f, encoding="utf-8").read()
    check("W %s uses only the standard library and no network or process spawning" % os.path.basename(f),
          not re.search(r"^\s*(import|from)\s+(socket|http|urllib|requests|subprocess|ssl|ftplib|smtplib)\b", src, re.M))
    check("W %s contains no provider names or credentials" % os.path.basename(f), not re.search(r"api[_-]?key|sk-[A-Za-z0-9]{10}|bearer|password", src, re.I))

# ================================================================== null-stub
NULL = os.path.join(ROOT, "acceptance", "null-stub")
check("N null-stub lives in the acceptance suite as kb.py", os.path.isfile(os.path.join(NULL, "kb.py")))
for args in ([], ["--root", "x", "init"], ["--root", "x", "submit", "m.json"], ["--root", "x", "run", "--until-idle"], ["--root", "x", "recover"],
             ["--root", "x", "status", "--json"], ["--root", "x", "stop", "--halt"], ["bogus"]):
    p = subprocess.run([sys.executable, "-B", os.path.join(NULL, "kb.py")] + args, capture_output=True, cwd=tempfile.gettempdir())
    check("N null-stub %s exits 1 and prints nothing" % (" ".join(args) or "(no arguments)"), p.returncode == 1 and p.stdout == b"", (p.returncode, p.stdout))
src = open(os.path.join(NULL, "kb.py"), encoding="utf-8").read()
check("N null-stub does nothing but exit 1 (no imports besides sys, no I/O)", re.findall(r"^\s*(?:import|from)\s+(\w+)", src, re.M) == ["sys"] and "open(" not in src)

# every existing scenario must be judged fail with the null-stub; the toy orchestrator passes the same scenarios
import kb_evaltool as E
import kb_scenario_exec as X
def run_scenario(orch_dir, scenario_path):
    """Same steps as tests/run_scn.sh: pack-equivalent world, executor, then the judge."""
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(orch_dir, os.path.join(tmp, "orch"), ignore=shutil.ignore_patterns("__pycache__", "bug.txt"))
        for sub in ("fake-supervisor", "fake-evaluator"):
            shutil.copytree(os.path.join(ROOT, "acceptance", sub), os.path.join(tmp, "suite", sub), ignore=shutil.ignore_patterns("__pycache__"))
        sc = json.load(open(scenario_path, encoding="utf-8"))
        os.makedirs(os.path.join(tmp, "files"))
        for k, v in sc["files"].items():
            json.dump(v, open(os.path.join(tmp, "files", k), "w"))
        shutil.copy(scenario_path, os.path.join(tmp, "scenario.json"))
        json.dump(sc.get("fake_supervisor", {}), open(os.path.join(tmp, "fake_script.json"), "w"))
        json.dump(sc.get("fake_evaluator", {}), open(os.path.join(tmp, "fake_eval_script.json"), "w"))
        X.W, X.ORCH, X.ROOT = tmp, os.path.join(tmp, "orch", "kb.py"), os.path.join(tmp, "root")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            X.main()
        ex = os.path.join(tmp, "exec.jsonl"); open(ex, "w").write(buf.getvalue())
        rt = None
        if os.path.isdir(X.ROOT):
            rt = os.path.join(tmp, "root.tar")
            with tarfile.open(rt, "w") as tf:
                tf.add(X.ROOT, arcname=".")
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            E.cmd_scenario_judge(types.SimpleNamespace(scenario=scenario_path, exec=ex, root_tar=rt))
        return json.loads(b.getvalue())
scenarios = sorted(glob.glob(os.path.join(HERE, "scenario*.json")))
check("N there is at least one existing scenario to run", len(scenarios) >= 1, scenarios)
failed_by_null = 0
for s in scenarios:
    v = run_scenario(NULL, s)
    ok = v["verdict"] == "fail"
    failed_by_null += ok
    check("N null-stub is judged fail on scenario %s (verdict %s)" % (os.path.basename(s), v["verdict"]), ok, v)
print("INFO null-stub judged fail on %d of %d existing scenarios" % (failed_by_null, len(scenarios)))
check("N null-stub judged fail on %d of %d scenarios (must be all)" % (failed_by_null, len(scenarios)), failed_by_null == len(scenarios) >= 1)
print("SUMMARY null-stub fail %d/%d" % (failed_by_null, len(scenarios)))
toy_scenarios = [x for x in scenarios if os.path.basename(x) == "scenario.json"]
check("N the toy control runs exactly the A01 scenario", len(toy_scenarios) == 1, toy_scenarios)
for s in toy_scenarios:      # the toy orchestrator only implements the normal path (A01)
    v = run_scenario(os.path.join(HERE, "toy"), s)
    check("N control: the toy orchestrator passes scenario %s with the same fakes in place (the judge is not failing everything)" % os.path.basename(s),
          v["verdict"] == "pass", v)
sys.exit(1 if fails else 0)
