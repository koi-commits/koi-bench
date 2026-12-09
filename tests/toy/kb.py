"""Toy orchestrator for offline tests of the scenario executor/judge/oracle. NOT the real orchestrator.
bug.txt: dup_promo violates O1; no_cas violates O2; bad_vhash, bad_eval, zero_checks, partial_checks violate O3
(verification record whose artifact_hash / evaluator_id / checks do not justify the promotion)."""
import hashlib, io, json, os, sys, tarfile
args = sys.argv[1:]
BUG = open(os.path.join(os.path.dirname(__file__), "bug.txt")).read().strip() if os.path.exists(os.path.join(os.path.dirname(__file__), "bug.txt")) else ""
root = args[args.index("--root") + 1]; args = args[args.index("--root") + 2:]
st_path = os.path.join(root, "state.json")
def load(): return json.load(open(st_path))
def save(s): json.dump(s, open(st_path, "w"))
def canon_hash(files):
    h = hashlib.sha256()
    for n in sorted(files, key=lambda s: s.encode()):
        h.update(n.encode() + b"\0f\0" + hashlib.sha256(files[n]).hexdigest().encode() + b"\n")
    return "sha256:" + h.hexdigest()
cmd = args[0]
if cmd == "init":
    os.makedirs(root, exist_ok=True); save({"jobs": []}); print("{}")
elif cmd == "submit":
    m = json.load(open(args[1])); s = load()
    s["jobs"].append({"job_id": "job-%06d" % (len(s["jobs"]) + 1), "request_key": m["request_key"], "status": "queued",
                      "stage": "build", "round": 0, "mode": m["mode"], "roles": m["roles"], "evaluator_id": m.get("evaluator_id"),
                      "attempts": [], "promotions": [], "verifications": []})
    save(s); print(json.dumps({"job_id": s["jobs"][-1]["job_id"], "deduplicated": False}))
elif cmd == "run":
    s = load()
    if os.environ.get("KB_CRASHPOINT") == "CP5":
        os._exit(137)
    for j in s["jobs"]:
        if j["status"] != "queued": continue
        files = {"out.txt": b"hello\n"}
        h = canon_hash(files)
        if BUG != "no_cas":
            p = os.path.join(root, "cas", "sha256", h[7:9]); os.makedirs(p, exist_ok=True)
            b = io.BytesIO()
            with tarfile.open(fileobj=b, mode="w") as tf:
                ti = tarfile.TarInfo("out.txt"); ti.size = 6; tf.addfile(ti, io.BytesIO(files["out.txt"]))
            open(os.path.join(p, h[7:]), "wb").write(b.getvalue())
        a = {"attempt_id": "att-%s-1" % j["job_id"], "attempt_no": 1, "stage": "build", "adapter_id": j["roles"]["builder"],
             "status": "collected", "failure_category": None, "claim_status": "valid"}
        j["attempts"].append(a)
        j["verifications"].append({"verification_id": "v1", "attempt_id": a["attempt_id"], "status": "pass",
                                   "artifact_hash": "sha256:" + "0" * 64 if BUG == "bad_vhash" else h,
                                   "evaluator_id": "other-evaluator" if BUG == "bad_eval" else j["evaluator_id"],
                                   "checks_total": 0 if BUG == "zero_checks" else 2,
                                   "checks_passed": 0 if BUG == "zero_checks" else 1 if BUG == "partial_checks" else 2})
        j["promotions"].append({"slot": "final#0", "artifact_hash": h, "attempt_id": a["attempt_id"]})
        if BUG == "dup_promo":
            j["promotions"].append({"slot": "final#0", "artifact_hash": h, "attempt_id": a["attempt_id"]})
        j["status"] = "promoted"; j["stage"] = "done"
    save(s)
elif cmd == "recover":
    pass
elif cmd == "status":
    s = load(); s["halted"] = False; print(json.dumps(s))
else:
    sys.exit(2)
