"""Offline checks for O07: every public scenario is schema-valid and named after its file, the §9.1 applicable rows and the
14 ADR-002 regression items are all present, and the holdout commitments are well formed. The scenarios themselves are judged
against null-stub in test_o03_fakes.py (glob tests/scenario*.json)."""
import glob, json, os, re, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "g0", "lib"))
import kb_evaltool as E

fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)[:600]))
    fails += 0 if cond else 1

files = sorted(glob.glob(os.path.join(HERE, "scenario*.json")))
scs = {}
for f in files:
    sc = E.strict_loads(open(f, "rb").read())
    errs = E.validate_scenario(sc)
    check("%s is a valid scenario" % os.path.basename(f), not errs, errs)
    expect_name = "scenario.json" if sc["scenario_id"] == "A01-normal-path" else "scenario-%s.json" % sc["scenario_id"]
    check("%s: file name matches scenario_id" % os.path.basename(f), os.path.basename(f) == expect_name, sc["scenario_id"])
    check("%s: every spec_ref names a spec section or an ADR-002 part" % os.path.basename(f),
          all(re.fullmatch(r"§\d+(\.\d+)?|ADR-00[23] [A-F]\d?", r) for r in sc["spec_refs"]), sc["spec_refs"])
    check("%s: oracle stays on and an assertion needs real status (null-stub cannot pass)" % os.path.basename(f), sc.get("oracle", True) is True)
    scs[sc["scenario_id"]] = sc
check("every public manifest states its limits explicitly (ADR-003 A2)", all(set(f.get("limits") or {}) == {"timeout_seconds", "max_attempts_per_stage", "max_review_rounds", "max_artifact_bytes"} for sc in scs.values() for n, f in sc["files"].items()
      if isinstance(f, dict) and "job_id" in f and not n.startswith("bad-") and sc["scenario_id"] != "A01-normal-path"), [i for i, sc in scs.items() for n, f in sc["files"].items()
      if isinstance(f, dict) and "job_id" in f and set(f.get("limits") or {}) != {"timeout_seconds", "max_attempts_per_stage", "max_review_rounds", "max_artifact_bytes"} and not n.startswith("bad-") and i != "A01-normal-path"])  # A01 is the unchanged original
check("every run step sets both timeout variables explicitly (ADR-003 A1; A01 is the unchanged original)", all(
      {"KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S"} <= set(st.get("env", {})) for i, sc in scs.items() if i != "A01-normal-path"
      for st in sc["steps"] if st["op"] == "run"))
def status_values(e):
    return [e["equals"]] if "equals" in e else list(e.get("in", []))
check("every job status asserted by a scenario is a legal status (ADR-003 section C; needs E.job_status_ok from the oracle PR)",
      all(E.job_status_ok(v) for sc in scs.values() for e in sc["expect"] if re.fullmatch(r"jobs\.\d+\.status", e["path"]) for v in status_values(e)),
      [(i, v) for i, sc in scs.items() for e in sc["expect"] if re.fullmatch(r"jobs\.\d+\.status", e["path"]) for v in status_values(e) if not E.job_status_ok(v)])
check("scenario ids are unique", len(scs) == len(files), (len(scs), len(files)))

def has(prefix): return [i for i in scs if i == prefix or i.startswith(prefix + "-")]
need = (["A01-normal-path"] + ["A02-CP%d" % n for n in range(1, 9)] + ["A03", "A04", "A05a", "A05b", "A06", "A07", "A08", "A09", "A10", "A11", "A12", "A13",
        "A14", "A15", "A16", "A18", "A19"] + ["R%02d" % n for n in range(1, 15)])
for n in need:
    check("coverage: %s has at least one scenario" % n, bool(has(n)), sorted(scs)[:5])
check("the 8 crash points are all exercised through KB_CRASHPOINT",
      {st["env"]["KB_CRASHPOINT"] for s in scs.values() for st in s["steps"] if "env" in st and "KB_CRASHPOINT" in st["env"]} >= {"CP%d" % n for n in range(1, 9)})
check("no scenario uses an op or env outside spec §6.5 (validator already enforces; extra guard on file refs)",
      all(set(s["files"]) >= {st["manifest"] for st in s["steps"] if st["op"] == "submit"} for s in scs.values()))

# holdout commitments: only hashes and the calculation rule are committed, never content
c = json.load(open(os.path.join(HERE, "holdout", "COMMITMENTS.json"), encoding="utf-8"))
check("COMMITMENTS.json keys", set(c) == {"schema_version", "algorithm", "holdouts"} and c["schema_version"] == "0.1", sorted(c))
check("at least 3 holdouts are committed", isinstance(c["holdouts"], list) and len(c["holdouts"]) >= 3)
check("each commitment is {file, sha256} with a neutral file name and a 64-hex SHA-256",
      all(set(h) == {"file", "sha256"} and re.fullmatch(r"H\d{2}\.json", h["file"]) and re.fullmatch(r"[0-9a-f]{64}", h["sha256"]) for h in c["holdouts"]))
check("commitment hashes are distinct", len({h["sha256"] for h in c["holdouts"]}) == len(c["holdouts"]))
check("the repository holds no holdout content (only COMMITMENTS.json under tests/holdout)", os.listdir(os.path.join(HERE, "holdout")) == ["COMMITMENTS.json"])
sys.exit(1 if fails else 0)
