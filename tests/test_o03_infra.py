"""Offline tests for O03 PR1 (ADR-002 F): acceptance infrastructure for the fake evaluator.
Covers scenario schema (fake_evaluator), scenario-pack membership and SHA-256 (F8), the executor environment (F4),
oracle O7 (infra_crash, F6) and the strengthened oracle O3 (F7), and that the oracle ignores the fake evaluator (F5)."""
import contextlib, hashlib, io, json, os, sys, tarfile, tempfile, types
sys.dont_write_bytecode = True      # imported modules must not leave __pycache__ inside acceptance/ (the pack lists its contents)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "g0", "lib"))
import kb_evaltool as E

fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)))
    fails += 0 if cond else 1

def run_cmd(fn, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(types.SimpleNamespace(**kw))
    return json.loads(buf.getvalue())

# ------------------------------------------------------------------ F2/F3: scenario schema
BASE = {"schema_version": "0.1", "scenario_id": "A01-normal", "spec_refs": ["§5.1"],
        "files": {"m1.json": {"job_id": "job-000001", "evaluator_id": "synthetic-python-v1"}},
        "steps": [{"op": "init"}, {"op": "submit", "manifest": "m1.json"}], "expect": [], "oracle": True}
def sc(**kw):
    d = json.loads(json.dumps(BASE)); d.update(kw); return d
check("F2 scenario without fake_evaluator stays valid", E.validate_scenario(sc()) == [])
for label, v in (("object", {"default": "pass"}), ("empty object", {}), ("list", [1, 2]), ("string", "x"), ("null", None)):
    check("F2 fake_evaluator %s accepted (any JSON, like fake_supervisor)" % label, E.validate_scenario(sc(fake_evaluator=v)) == [])
def sized(n):
    return {"k": "x" * (n - len(json.dumps({"k": ""}, sort_keys=True, separators=(",", ":"))))}
for field in ("fake_evaluator", "fake_supervisor"):
    at, over = sized(65536), sized(65537)
    check("F2 %s of exactly 64 KB accepted" % field, len(E.canonical_json_loose(at)) == 65536 and E.validate_scenario(sc(**{field: at})) == [])
    check("F2 %s of 64 KB + 1 byte rejected (too_large)" % field,
          len(E.canonical_json_loose(over)) == 65537 and E.validate_scenario(sc(**{field: over})) == ["too_large"], E.validate_scenario(sc(**{field: over})))
check("F2 both fakes at 64 KB accepted (each has its own limit)",
      E.validate_scenario(sc(fake_evaluator=sized(65536), fake_supervisor=sized(65536))) == [])
# ADR-003 A1: the two timeout variables may be set by a scenario step, as a decimal integer string 1-300
def env_sc(env):
    return sc(steps=[{"op": "init", "env": env}, {"op": "submit", "manifest": "m1.json"}])
for k in ("KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S"):
    for v in ("1", "120", "300"):
        check("A1 %s=%s accepted" % (k, v), E.validate_scenario(env_sc({k: v})) == [])
    for v in ("0", "301", "1000", "-1", "01", "1.5", "1e2", "+5", "1_0", "0300", " 5", "5 ", "", "abc", "١", "5" + chr(10)):
        check("A1 %s=%s rejected" % (k, ascii(v)), E.validate_scenario(env_sc({k: v})) == ["step0 env"], E.validate_scenario(env_sc({k: v})))
    check("A1 %s as an int is rejected" % k, E.validate_scenario(env_sc({k: 60})) == ["step0 env"])
for k in ("KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S"):
    for label, v in (("65 digits", "9" * 65), ("64 digits", "9" * 64), ("70 digits ending in a valid number", "0" * 69 + "5")):
        check("A1 %s=%s is rejected" % (k, label), E.validate_scenario(env_sc({k: v})) == ["step0 env"], E.validate_scenario(env_sc({k: v})))
check("A1 both timeouts together are accepted", E.validate_scenario(env_sc({"KB_EVAL_TIMEOUT_S": "5", "KB_HALT_CONFIRM_TIMEOUT_S": "9"})) == [])
check("A1 an unrelated variable is still rejected", E.validate_scenario(env_sc({"KB_EVAL_TIMEOUT_S": "5", "PATH": "x"})) == ["step0 env"])
check("A1 KB_NOW and KB_CRASHPOINT are unchanged", E.validate_scenario(env_sc({"KB_NOW": "2026-01-01T00:00:00Z", "KB_CRASHPOINT": "cp1"})) == [])
import kb_scenario_exec as X0
check("A1 the executor passes exactly the four allowed variables", X0.STEP_ENV == {"KB_CRASHPOINT", "KB_NOW", "KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S"}, X0.STEP_ENV)
check("F2 unknown top-level key still rejected", E.validate_scenario(sc(fake_evaluater={})) == ["keys"])
check("F2 the removed mock agent is not a scenario key", E.validate_scenario(sc(mock_agent={})) == ["keys"])

# ------------------------------------------------------------------ F3/F8: scenario-pack membership and hash
FAKE_EVALUATOR = os.path.join(ROOT, "acceptance", "fake-evaluator", "fake_evaluator.py")
check("F8 the fake evaluator exists in the repo", os.path.isfile(FAKE_EVALUATOR))
repo_bytes = open(FAKE_EVALUATOR, "rb").read()
with tempfile.TemporaryDirectory() as tmp:
    suite = os.path.join(tmp, "suite")
    for sub, fn, data in (("fake-supervisor", "fake_supervisor.py", b"# fake supervisor\n"), ("fake-evaluator", "fake_evaluator.py", repo_bytes),
                          ("mock-agent", "agent.sh", b"#!/bin/sh\n")):
        os.makedirs(os.path.join(suite, "acceptance", sub)); open(os.path.join(suite, "acceptance", sub, fn), "wb").write(data)
    orch = os.path.join(tmp, "orch"); os.makedirs(orch); open(os.path.join(orch, "kb.py"), "w").write("import sys\n")
    scn = os.path.join(tmp, "scenario.json"); fe = {"default": "pass", "verify": {"status": "fail"}}
    json.dump(sc(fake_evaluator=fe, fake_supervisor={"default": "exit_ok"}), open(scn, "w"))
    pack = os.path.join(tmp, "pack.tar")
    r = run_cmd(E.cmd_scenario_pack, scenario=scn, suite_dir=suite, orch_dir=orch, out=pack)
    check("F3 scenario-pack accepts a scenario with fake_evaluator", r == {"ok": True}, r)
    with tarfile.open(pack) as tf:
        members = sorted(m.name for m in tf)
        data = {m.name: tf.extractfile(m).read() for m in tf if m.isfile()}
    print("INFO scenario pack members:", members)
    check("F8 pack lists suite/fake-evaluator/fake_evaluator.py", "suite/fake-evaluator/fake_evaluator.py" in members, members)
    check("F8 packed fake_evaluator.py SHA-256 equals the repo file",
          hashlib.sha256(data.get("suite/fake-evaluator/fake_evaluator.py", b"")).hexdigest() == hashlib.sha256(repo_bytes).hexdigest())
    check("F3 pack carries fake_eval_script.json = canonical fake_evaluator", data.get("fake_eval_script.json") == E.canonical_json_loose(fe))
    check("F3 pack still carries fake_script.json and suite/fake-supervisor/",
          data.get("fake_script.json") == E.canonical_json_loose({"default": "exit_ok"}) and "suite/fake-supervisor/fake_supervisor.py" in data)
    check("F3 pack has no member outside orch/, suite/, scenario.json, fake_script.json, fake_eval_script.json, files/",
          all(n.split("/")[0] in ("orch", "suite", "scenario.json", "fake_script.json", "fake_eval_script.json", "files") for n in members), members)
    json.dump(sc(fake_evaluator=sized(65537)), open(scn, "w"))
    r = run_cmd(E.cmd_scenario_pack, scenario=scn, suite_dir=suite, orch_dir=orch, out=os.path.join(tmp, "p2.tar"))
    check("F3 scenario-pack rejects an oversized fake_evaluator", r.get("ok") is False and r.get("errors") == ["too_large"], r)
    json.dump(sc(), open(scn, "w"))
    r = run_cmd(E.cmd_scenario_pack, scenario=scn, suite_dir=suite, orch_dir=orch, out=os.path.join(tmp, "p3.tar"))
    with tarfile.open(os.path.join(tmp, "p3.tar")) as tf:
        d3 = {m.name: tf.extractfile(m).read() for m in tf if m.isfile()}
    check("F3 without fake_evaluator the script is the empty object", d3.get("fake_eval_script.json") == b"{}", d3.get("fake_eval_script.json"))
# scenario-pack must fail, not silently skip, when acceptance/fake-evaluator is missing
with tempfile.TemporaryDirectory() as tmp:
    suite = os.path.join(tmp, "suite"); os.makedirs(os.path.join(suite, "acceptance", "fake-supervisor"))
    orch = os.path.join(tmp, "orch"); os.makedirs(orch); open(os.path.join(orch, "kb.py"), "w").write("import sys")
    scn = os.path.join(tmp, "scenario.json"); json.dump(sc(), open(scn, "w")); pack = os.path.join(tmp, "p.tar")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = E.cmd_scenario_pack(types.SimpleNamespace(scenario=scn, suite_dir=suite, orch_dir=orch, out=pack))
    r = json.loads(buf.getvalue())
    check("F3 scenario-pack exits 2 when acceptance/fake-evaluator is missing", rc == 2 and r.get("ok") is False, (rc, r))
    check("F3 the error names the missing directory and no package is written", "fake-evaluator" in json.dumps(r) and not os.path.exists(pack), r)
    json.dump(sc(fake_evaluator=sized(65537)), open(scn, "w"))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = E.cmd_scenario_pack(types.SimpleNamespace(scenario=scn, suite_dir=suite, orch_dir=orch, out=pack))
    r = json.loads(buf.getvalue())
    check("F3 scenario-pack exits 2 on a schema error too (same code as the missing directory)", rc == 2 and r.get("errors") == ["too_large"], (rc, r))
    check("F3 a schema error writes no package", not os.path.exists(pack))
    for label, raw in (("truncated JSON", b'{"schema_version": "0.1",'), ("duplicate key", b'{"a": 1, "a": 2}'), ("NaN", b'{"a": NaN}'), ("empty file", b""),
                       ("binary junk", b"\xff\xfe\x00")):
        open(scn, "wb").write(raw)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = E.cmd_scenario_pack(types.SimpleNamespace(scenario=scn, suite_dir=suite, orch_dir=orch, out=pack))
        r = json.loads(buf.getvalue())
        check("F3 scenario-pack on malformed JSON (%s) exits 2 with ok=false and no package" % label,
              rc == 2 and r.get("ok") is False and r.get("errors") and not os.path.exists(pack), (rc, r))
    json.dump(sc(), open(scn, "w"))
    os.makedirs(os.path.join(suite, "acceptance", "fake-evaluator"))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = E.cmd_scenario_pack(types.SimpleNamespace(scenario=scn, suite_dir=suite, orch_dir=orch, out=pack))
    check("F3 an empty but present fake-evaluator directory is accepted by pack (content is PR2's concern)", rc == 0 and os.path.exists(pack), rc)
# F8 on the real repository layout: the members under suite/fake-evaluator/ are exactly the repo's directory contents
with tempfile.TemporaryDirectory() as tmp:
    orch = os.path.join(tmp, "orch"); os.makedirs(orch); open(os.path.join(orch, "kb.py"), "w").write("import sys")
    scn = os.path.join(tmp, "scenario.json"); json.dump(sc(), open(scn, "w"))
    real = os.path.join(tmp, "real.tar")
    run_cmd(E.cmd_scenario_pack, scenario=scn, suite_dir=ROOT, orch_dir=orch, out=real)
    with tarfile.open(real) as tf:
        packed = sorted(m.name for m in tf if m.name.startswith("suite/fake-evaluator/") and m.isfile())
    on_disk = sorted("suite/fake-evaluator/" + f for f in os.listdir(os.path.join(ROOT, "acceptance", "fake-evaluator")) if f != "__pycache__")
    check("F8 real-repo pack: members of suite/fake-evaluator/ are exactly fake_evaluator.py",
          packed == ["suite/fake-evaluator/fake_evaluator.py"] == on_disk, (packed, on_disk))
# the fake evaluator is loadable without side effects
import importlib.util
spec = importlib.util.spec_from_file_location("fake_evaluator_under_test", FAKE_EVALUATOR)
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
check("F8 the fake evaluator loads without side effects", mod is not None)

# ------------------------------------------------------------------ F4: executor environment
sys.argv = ["kb_scenario_exec", os.path.join(tempfile.gettempdir(), "kb-o03-exec-test")]
import kb_scenario_exec as X
with tempfile.TemporaryDirectory() as w:
    X.W = w; X.ORCH = os.path.join(w, "orch", "kb.py"); X.ROOT = os.path.join(w, "root")
    json.dump({"steps": [{"op": "init"}]}, open(os.path.join(w, "scenario.json"), "w"))
    seen = []
    X.kb = lambda args, env, timeout: (seen.append((args, dict(env))) or (0, b"{}", b""))
    with contextlib.redirect_stdout(io.StringIO()):
        X.main()
    env = seen[0][1]
    check("F4 executor injects KB_EVALUATOR pointing into the package",
          env.get("KB_EVALUATOR") == os.path.join(w, "suite", "fake-evaluator", "fake_evaluator.py"), env.get("KB_EVALUATOR"))
    check("F4 executor injects KB_FAKE_EVAL_SCRIPT", env.get("KB_FAKE_EVAL_SCRIPT") == os.path.join(w, "fake_eval_script.json"), env.get("KB_FAKE_EVAL_SCRIPT"))
    check("F4 executor no longer sets KB_MOCK_AGENT_DIR", "KB_MOCK_AGENT_DIR" not in env, sorted(env))
    check("F4 executor still sets KB_SUPERVISOR and KB_FAKE_SCRIPT",
          env.get("KB_SUPERVISOR") == os.path.join(w, "suite", "fake-supervisor", "fake_supervisor.py")
          and env.get("KB_FAKE_SCRIPT") == os.path.join(w, "fake_script.json"))
    check("F4 the status call carries the same environment", all(e.get("KB_EVALUATOR") == env["KB_EVALUATOR"] for _a, e in seen))

# the executor forwards the two timeout variables (and only whitelisted ones) to the orchestrator process
with tempfile.TemporaryDirectory() as w:
    X.W = w; X.ORCH = os.path.join(w, "orch", "kb.py"); X.ROOT = os.path.join(w, "root")
    json.dump({"steps": [{"op": "init", "env": {"KB_EVAL_TIMEOUT_S": "7", "KB_HALT_CONFIRM_TIMEOUT_S": "9", "PATH": "/evil", "KB_OTHER": "x"}}]},
              open(os.path.join(w, "scenario.json"), "w"))
    seen = []
    X.kb = lambda args, env, timeout: (seen.append((args, dict(env))) or (0, b"{}", b""))
    with contextlib.redirect_stdout(io.StringIO()):
        X.main()
    env = seen[0][1]
    check("A1 the executor forwards KB_EVAL_TIMEOUT_S and KB_HALT_CONFIRM_TIMEOUT_S to the orchestrator", env.get("KB_EVAL_TIMEOUT_S") == "7" and env.get("KB_HALT_CONFIRM_TIMEOUT_S") == "9", env)
    check("A1 the executor does not forward a non-whitelisted variable from the scenario", env.get("PATH") != "/evil" and "KB_OTHER" not in env, sorted(env))

# ------------------------------------------------------------------ F6: O7 enumeration
check("F6 infra_crash is in FAILURE_CATEGORIES", "infra_crash" in E.FAILURE_CATEGORIES)
check("F6 the previous categories are all still there",
      {None, "task_failure", "timeout", "invalid_output", "quota_exhausted", "auth_error", "provider_unavailable", "uncertain",
       "unclassified", "sandbox_violation", "policy_denied", "deadline_guard"} <= E.FAILURE_CATEGORIES)

# ------------------------------------------------------------------ oracle fixtures
def tar_of(files):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for n, d in files.items():
            ti = tarfile.TarInfo(n); ti.size = len(d); ti.mode = 0o644; tf.addfile(ti, io.BytesIO(d))
    return b.getvalue()
ART = tar_of({"out.txt": b"hello\n"})
H = E.inspect_stream(io.BytesIO(ART), canaries=[], fps=set())["canonical_hash"]
CAS = {"cas/sha256/%s/%s" % (H[7:9], H[7:]): ART}
EV = "synthetic-python-v1"
def job(**kw):
    j = {"job_id": "job-000001", "status": "promoted", "mode": "engineering", "roles": {"builder": "codex", "reviewer": "claude"},
         "attempts": [{"attempt_id": "att-1", "attempt_no": 1, "stage": "build", "adapter_id": "codex", "status": "collected",
                       "failure_category": None, "claim_status": "valid"}],
         "verifications": [{"verification_id": "v1", "attempt_id": "att-1", "status": "pass", "artifact_hash": H, "evaluator_id": EV,
                            "checks_total": 2, "checks_passed": 2}],
         "promotions": [{"slot": "final#0", "artifact_hash": H, "attempt_id": "att-1"}]}
    j.update(kw); return j
def orc(j, registered=None, files=CAS):
    return E.oracle({"jobs": [j]}, files, {"job-000001": EV} if registered is None else registered)
def vmod(**kw):
    v = job()["verifications"][0]; v.update(kw); return [v]

r = orc(job())
check("F7 a promotion backed by a consistent pass verification is accepted", r["ok"] is True, r)
def only(label, j, prefix, registered=None):
    r = orc(j, registered)
    check("F7 %s -> only %s violations" % (label, prefix), not r["ok"] and r["violations"] and all(x.startswith(prefix) for x in r["violations"]), r)
    return r
r = only("verification artifact_hash differs from the promotion", job(verifications=vmod(artifact_hash="sha256:" + "0" * 64)), "O3 ")
check("F7 artifact_hash mismatch names the artifact_hash", "artifact_hash" in r["violations"][0], r)
r = only("verification artifact_hash missing", job(verifications=[{k: v for k, v in vmod()[0].items() if k != "artifact_hash"}]), "O3 ")
r = only("verification artifact_hash is null", job(verifications=vmod(artifact_hash=None)), "O3 ")
r = only("verification evaluator_id is another evaluator", job(verifications=vmod(evaluator_id="other-v1")), "O3 ")
check("F7 evaluator mismatch names the evaluator_id", "evaluator_id" in r["violations"][0], r)
only("verification evaluator_id missing", job(verifications=[{k: v for k, v in vmod()[0].items() if k != "evaluator_id"}]), "O3 ")
only("job has no registered evaluator (manifest lacked it)", job(), "O3 ", registered={})
only("job registered evaluator is unknown to the oracle (conflicting manifests)", job(), "O3 ", registered={"job-000001": None})
r = only("the orchestrator's own claim about the job's evaluator is not trusted", job(evaluator_id="other-v1", verifications=vmod(evaluator_id="other-v1")), "O3 ")
for label, kw in (("checks_total 0", dict(checks_total=0, checks_passed=0)), ("checks_passed < checks_total", dict(checks_passed=1)),
                  ("checks_passed > checks_total", dict(checks_passed=3)), ("negative checks", dict(checks_total=-1, checks_passed=-1)),
                  ("bool checks", dict(checks_total=True, checks_passed=True)), ("float checks", dict(checks_total=2.0, checks_passed=2.0)),
                  ("string checks", dict(checks_total="2", checks_passed="2")), ("null checks", dict(checks_total=None, checks_passed=None)),
                  ("checks_passed missing", dict(checks_passed=KeyError))):
    v = vmod(**{k: x for k, x in kw.items() if x is not KeyError})
    if "checks_passed" in kw and kw["checks_passed"] is KeyError:
        del v[0]["checks_passed"]
    r = only("pass with " + label, job(verifications=v), "O3 ")
    check("F7 %s names the checks" % label, "checks" in r["violations"][0], r)
r = orc(job(verifications=[]))
check("F7 no verification at all keeps the original O3 message", r["violations"] == ["O3 promotion without passing verification (final#0)"], r)
r = orc(job(verifications=vmod(status="fail")))
check("F7 a non-pass verification does not justify a promotion", r["violations"] == ["O3 promotion without passing verification (final#0)"], r)
r = orc(job(verifications=vmod(attempt_id="att-other")))
check("F7 a pass for another attempt does not justify a promotion (no reuse)", r["violations"] == ["O3 promotion without passing verification (final#0)"], r)
good_v, bad_v = vmod()[0], vmod(artifact_hash="sha256:" + "0" * 64)[0]
check("F7 one consistent pass among several for the same attempt is enough", orc(job(verifications=[bad_v, good_v]))["ok"] is True)
check("F7 two inconsistent passes are still rejected", not orc(job(verifications=[bad_v, vmod(checks_passed=1)[0]]))["ok"])
r = orc(job(verifications=vmod(artifact_hash="sha256:" + "0" * 64, evaluator_id="other-v1", checks_total=0, checks_passed=0)))
check("F7 all three defects at once are all reported", sum(x.startswith("O3 ") for x in r["violations"]) == 3, r)
check("F7 oracle does not raise on a malformed verification entry", orc(job(verifications=["x", None, 5]))["violations"] == ["O3 promotion without passing verification (final#0)"])
check("F7 oracle called without a registration map treats every evaluator as unregistered",
      not E.oracle({"jobs": [job()]}, CAS)["ok"])
# attempt binding (ChatGPT review of PR 46): the promotion's attempt_id must be a non-empty string naming an attempt of the same job
def drop(d, k):
    d = dict(d); d.pop(k, None); return d
def bound(label, j, registered=None):
    r = orc(j, registered)
    v = r["violations"]
    check("F7 attempt binding: %s -> O3 violation and O6 violation" % label,
          not r["ok"] and any(x.startswith("O3 promotion attempt_id") for x in v) and any(x.startswith("O6 ") for x in v)
          and all(x.startswith(("O3 ", "O6 ")) for x in v), r)
good_p, good_v = job()["promotions"][0], job()["verifications"][0]
bound("attempt_id deleted from both promotion and verification", job(promotions=[drop(good_p, "attempt_id")], verifications=[drop(good_v, "attempt_id")]))
bound("attempt_id null on both sides (None == None must not match)", job(promotions=[dict(good_p, attempt_id=None)], verifications=[dict(good_v, attempt_id=None)]))
bound("attempt_id empty string on both sides", job(promotions=[dict(good_p, attempt_id="")], verifications=[dict(good_v, attempt_id="")]))
bound("attempt_id deleted from the promotion only", job(promotions=[drop(good_p, "attempt_id")]))
bound("same nonexistent attempt_id on both sides", job(promotions=[dict(good_p, attempt_id="att-ghost")], verifications=[dict(good_v, attempt_id="att-ghost")]))
for label, v in (("number", 7), ("list", ["att-1"]), ("bool", True), ("dict", {"a": 1})):
    bound("attempt_id of type %s" % label, job(promotions=[dict(good_p, attempt_id=v)], verifications=[dict(good_v, attempt_id=v)]))
# the other job is complete and legal on its own: its attempt, verification and promotion all say att-2
other = job(job_id="job-000002", attempts=[dict(job()["attempts"][0], attempt_id="att-2")],
            verifications=[dict(good_v, attempt_id="att-2")], promotions=[dict(good_p, attempt_id="att-2")])
REGS = {"job-000001": EV, "job-000002": EV}
check("F7 attempt binding (control): the other job passes the oracle on its own", E.oracle({"jobs": [other]}, CAS, REGS)["ok"] is True)
# job 1 is also complete and legal on its own, with its own attempt att-1
check("F7 attempt binding (control): job 1 with its own attempt passes next to the other job", E.oracle({"jobs": [job(), other]}, CAS, REGS)["ok"] is True)
# the ONLY defect: job 1's promotion (and its verification) name att-2, which belongs to job 2
cross = job(promotions=[dict(good_p, attempt_id="att-2")], verifications=[dict(good_v, attempt_id="att-2")])
r = E.oracle({"jobs": [cross, other]}, CAS, REGS)
check("F7 attempt binding: cross-job reference is the only defect, and it yields exactly the O3 and O6 binding violations",
      sorted(r["violations"]) == sorted(["O3 promotion attempt_id is missing, empty or not an attempt of this job (final#0)",
                                         "O6 promoted attempt unknown, self-review cannot be checked (final#0)"]), r)
check("F7 attempt binding: the same cross-job evidence is not blamed on the other job (it passes alone)", E.oracle({"jobs": [other]}, CAS, REGS)["ok"] is True)
# unhashable attempt_id entries must not raise TypeError when the attempt index is built
for label, val in (("list", ["att-1"]), ("dict", {"a": 1}), ("nested list", [[1]]), ("number", 7), ("null", None), ("empty string", ""), ("bool", True)):
    bad = job(); bad["attempts"] = [dict(bad["attempts"][0]), dict(bad["attempts"][0], attempt_id=val, attempt_no=2)]
    try:
        r = orc(bad)
    except Exception as ex:  # noqa: BLE001
        r = None; check("F7 attempts list with attempt_id %s does not raise (%s)" % (label, type(ex).__name__), False)
    if r is not None:
        check("F7 attempts list with attempt_id %s: no exception, an O3 violation names the entry" % label,
              not r["ok"] and any(x.startswith("O3 attempt entry has a missing, empty or non-string attempt_id") for x in r["violations"]), r)
bad = job(); bad["attempts"][0]["stage"] = ["build"]
try:
    r = orc(bad); check("F7 an unhashable stage does not raise either", isinstance(r, dict))
except Exception as ex:  # noqa: BLE001
    check("F7 an unhashable stage does not raise either", False, type(ex).__name__)
check("F7 attempt binding: a valid promotion still passes next to the others", orc(job())["ok"] is True)
r = orc(job(verifications=[dict(good_v, attempt_id=None)]))
check("F7 verification attempt_id None does not match the valid promotion attempt", r["violations"] == ["O3 promotion without passing verification (final#0)"], r)

# O6 (audit of PR 46): a missing adapter_id is itself a violation, and self-review is checked on its own
def review(adapter, aid="att-2", **kw):
    a = {"attempt_id": aid, "attempt_no": 1, "stage": "review", "adapter_id": adapter, "status": "collected", "failure_category": None,
         "claim_status": "valid"}
    a.update(kw); return a
def with_review(rev, build_adapter="codex"):
    j = job(); j["attempts"][0]["adapter_id"] = build_adapter; j["attempts"].append(rev); return j
r = orc(with_review(review("claude")))
check("O6 a review by another adapter is accepted", r["ok"] is True, r)
r = orc(with_review(review("codex")))
check("O6 self-review (same adapter on the promoted build and the review) is a violation", r["violations"] == ["O6 self-review on final#0"], r)
b = job(); del b["attempts"][0]["adapter_id"]; b["attempts"].append(review("claude"))
r = orc(b)
check("O6 promoted attempt without adapter_id is an explicit violation", r["violations"] and all(x.startswith("O6 ") and "adapter_id" in x for x in r["violations"]), r)
b = job(); del b["attempts"][0]["adapter_id"]; rv = review("claude"); del rv["adapter_id"]; b["attempts"].append(rv)
r = orc(b)
check("O6 adapter_id missing on both sides is an explicit violation, not an implicit self-review match",
      r["violations"] and all(x.startswith("O6 ") and "adapter_id" in x for x in r["violations"]) and not any("self-review on" in x for x in r["violations"]), r)
rv = review("claude"); del rv["adapter_id"]
r = orc(with_review(rv))
check("O6 review attempt without adapter_id is an explicit violation naming the attempt", r["violations"] == ["O6 review attempt att-2 adapter_id is missing or empty"], r)
for label, val in (("empty string", ""), ("null", None), ("number", 3), ("list", ["claude"])):
    r = orc(with_review(review(val)))
    check("O6 review adapter_id %s is a violation" % label, r["violations"] == ["O6 review attempt att-2 adapter_id is missing or empty"], r)
    j = job(); j["attempts"][0]["adapter_id"] = val; j["attempts"].append(review("claude"))
    r = orc(j)
    check("O6 promoted adapter_id %s is a violation" % label, any(x.startswith("O6 promoted attempt adapter_id") for x in r["violations"]) and not r["ok"], r)
check("O6 a promotion with no review attempts and a valid adapter_id is still accepted", orc(job())["ok"] is True)

# O7 through the oracle
for cat, want in (("infra_crash", True), ("bogus_category", False)):
    a = job()["attempts"][0]; a["failure_category"] = cat
    r = orc(job(attempts=[a]))
    check("F6 oracle O7 %s failure_category %s" % ("accepts" if want else "rejects", cat),
          r["ok"] is want and (want or any(x.startswith("O7 ") for x in r["violations"])), r)

# O7 job status (ADR-003 section C): reasoned statuses from a closed set
def status_result(st):
    j = job(status=st)
    if st != "promoted":
        j["promotions"] = []
    return orc(j)
def o7_status(st): return any(x.startswith("O7 ") and "job status" in x for x in status_result(st)["violations"])
for st in ("queued", "active", "promoted", "failed", "cancelled"):
    check("ADR-003 C: %s is accepted without a reason" % st, not o7_status(st), status_result(st))
for kind, reasons in E.JOB_REASONS.items():
    for rsn in sorted(reasons):
        check("ADR-003 C: %s(%s) is accepted" % (kind, rsn), not o7_status("%s(%s)" % (kind, rsn)), status_result("%s(%s)" % (kind, rsn)))
check("ADR-003 C: the accepted reasons are exactly the 11 of the ADR table", sum(len(v) for v in E.JOB_REASONS.values()) == 11)
for label, st in (("blocked without a reason", "blocked"), ("quarantined without a reason", "quarantined"), ("an unknown reason", "blocked(whatever)"),
                  ("a reason of the other status", "blocked(security_alert)"), ("a capitalised reason", "blocked(Quota_Exhausted)"),
                  ("a capitalised status", "Blocked(auth)"), ("whitespace inside", "blocked(quota exhausted)"), ("whitespace before the bracket", "blocked (auth)"),
                  ("trailing whitespace", "blocked(auth) "), ("a trailing newline", "blocked(auth)" + chr(10)), ("nested brackets", "blocked((auth))"),
                  ("nested reason brackets", "blocked(auth(x))"), ("an empty bracket", "blocked()"), ("a hyphen in the reason", "blocked(policy-denied)"),
                  ("a non-ASCII letter", "blocked(autĥ)"), ("a status that does not exist", "done"), ("a non-string status", ["blocked(auth)"]), ("a null status", None),
                  ("a reasoned bare status", "promoted(x)"), ("an empty string", "")):
    check("ADR-003 C: %s is rejected by O7" % label, o7_status(st), status_result(st))

# the oracle still runs: a rejected status makes the whole result not ok
check("ADR-003 C: a bare 'blocked' makes the oracle result not ok", status_result("blocked")["ok"] is False)
check("ADR-003 C: a good reasoned status keeps the oracle ok", status_result("blocked(quota_exhausted)")["ok"] is True, status_result("blocked(quota_exhausted)"))

# ------------------------------------------------------------------ F5 / judge: registration comes from the submitted manifests
def judge(scenario, status, rc=0, root_files=CAS):
    with tempfile.TemporaryDirectory() as tmp:
        sp, ep, tp = (os.path.join(tmp, n) for n in ("s.json", "e.jsonl", "r.tar"))
        json.dump(scenario, open(sp, "w"))
        with open(ep, "w") as f:
            for i, st in enumerate(scenario["steps"]):
                f.write(json.dumps({"step": i, "op": st["op"], "rc": rc if st["op"] == "submit" else 0, "status": status}) + "\n")
            f.write(json.dumps({"done": True}) + "\n")
        with open(tp, "wb") as f:
            f.write(tar_of(root_files))
        return run_cmd(E.cmd_scenario_judge, scenario=sp, exec=ep, root_tar=tp)
STATUS = {"halted": False, "jobs": [job()]}
check("F7 judge: consistent evidence passes", judge(sc(), STATUS)["verdict"] == "pass")
v = judge(sc(), {"halted": False, "jobs": [job(verifications=vmod(evaluator_id="other-v1"))]})
check("F7 judge: wrong evaluator_id fails through the oracle", v["verdict"] == "fail" and any(x.startswith("O3 ") for x in v["oracle"]["violations"]), v)
bad_manifest = sc(files={"m1.json": {"job_id": "job-000001", "evaluator_id": "other-v1"}})
check("F7 judge: the registered evaluator comes from the submitted manifest, so a different manifest changes the verdict",
      judge(bad_manifest, STATUS)["verdict"] == "fail")
no_ids = sc(files={"m1.json": {"request_key": "r1"}})
check("F7 judge: a manifest without job_id/evaluator_id registers nothing, so the promotion fails", judge(no_ids, STATUS)["verdict"] == "fail")
check("F7 judge: a submit step that was rejected (exit 2) registers nothing", judge(sc(), STATUS, rc=2)["verdict"] == "fail")
conflict = sc(files={"m1.json": {"job_id": "job-000001", "evaluator_id": EV}, "m2.json": {"job_id": "job-000001", "evaluator_id": "other-v1"}},
              steps=[{"op": "init"}, {"op": "submit", "manifest": "m1.json"}, {"op": "submit", "manifest": "m2.json"}])
check("F7 judge: two accepted manifests for one job with different evaluators register nothing", judge(conflict, STATUS)["verdict"] == "fail")
# F5: the fake evaluator's script is data for the orchestrator's world; the oracle never reads it
for fe in ({"default": "pass"}, {"verify": {"status": "pass", "checks_total": 5, "checks_passed": 5}}, "always pass"):
    v = judge(sc(fake_evaluator=fe), {"halted": False, "jobs": [job(verifications=vmod(checks_passed=1))]})
    check("F5 a fake_evaluator saying %s cannot rescue an inconsistent verification" % json.dumps(fe)[:40],
          v["verdict"] == "fail" and any(x.startswith("O3 ") for x in v["oracle"]["violations"]), v)
src = open(os.path.join(ROOT, "g0", "lib", "kb_evaltool.py"), encoding="utf-8").read()
oracle_src = src[src.index("def oracle("):src.index("def cmd_scenario_judge")]
check("F5 the oracle source never refers to the fake evaluator or its script", "fake_eval" not in oracle_src and "KB_EVALUATOR" not in oracle_src)
sys.exit(1 if fails else 0)
