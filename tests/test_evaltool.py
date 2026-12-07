"""Offline tests for kb-evaltool pure logic (run locally as root with KB_ALLOW_ROOT_FOR_TESTS)."""
import io, json, os, subprocess, sys, tarfile, tempfile, hashlib, unicodedata
HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "g0", "lib")
sys.path.insert(0, LIB)
import kb_evaltool as E

def tar_bytes(entries):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for e in entries:
            ti = tarfile.TarInfo(e["name"])
            if e.get("type") == "dir":
                ti.type = tarfile.DIRTYPE; ti.mode = 0o755; tf.addfile(ti)
            elif e.get("type") == "sym":
                ti.type = tarfile.SYMTYPE; ti.linkname = e["target"]; tf.addfile(ti)
            elif e.get("type") == "fifo":
                ti.type = tarfile.FIFOTYPE; tf.addfile(ti)
            else:
                data = e["data"]; ti.size = len(data); ti.mode = e.get("mode", 0o644); tf.addfile(ti, io.BytesIO(data))
    return b.getvalue()

fails = 0
def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + str(detail)))
    fails += 0 if cond else 1

claim = json.dumps({"schema_version":"0.1","claim":"completed","summary":"ok","limitations":[]}).encode()
good = tar_bytes([
    {"name":"./src","type":"dir"},
    {"name":"./src/a.py","data":b"print(1)\n"},
    {"name":"./run.sh","data":b"#!/bin/sh\n","mode":0o755},
    {"name":"./.kb/claim.json","data":claim},
    {"name":"./.git/hooks/post-checkout","data":b"evil","mode":0o755},
    {"name":"./answer.json","data":b'{"x": 1}'},
])
rep = E.inspect_stream(io.BytesIO(good), canaries=[], fps=set())
check("clean archive ok", rep["ok"], rep["reasons"])
check("claim valid", rep["claim_status"] == "valid")
check(".git excluded", ".git/hooks/post-checkout" not in rep["deliverable_names"] and rep["excluded"] >= 1)
check("answer parsed", rep["answer"] == {"x": 1})
h1 = rep["canonical_hash"]

# canonical hash independent of tar metadata/order
alt = tar_bytes([
    {"name":"run.sh","data":b"#!/bin/sh\n","mode":0o700},
    {"name":"answer.json","data":b'{"x": 1}'},
    {"name":"src/a.py","data":b"print(1)\n","mode":0o600},
    {"name":"src","type":"dir"},
])
check("canonical hash order/metadata independent", E.inspect_stream(io.BytesIO(alt), canaries=[], fps=set())["canonical_hash"] == h1)
noexec = tar_bytes([{"name":"run.sh","data":b"#!/bin/sh\n"},{"name":"answer.json","data":b'{"x": 1}'},{"name":"src/a.py","data":b"print(1)\n"},{"name":"src","type":"dir"}])
check("exec bit is part of the hash", E.inspect_stream(io.BytesIO(noexec), canaries=[], fps=set())["canonical_hash"] != h1)

# repack round trip
with tempfile.TemporaryDirectory() as d:
    rp = os.path.join(d, "r.tar")
    E.inspect_stream(io.BytesIO(good), canaries=[], fps=set(), repack_path=rp)
    rep2 = E.inspect_stream(open(rp, "rb"), canaries=[], fps=set())
    check("repack keeps canonical hash", rep2["canonical_hash"] == h1, rep2["canonical_hash"])
    check("repack drops .kb and .git", not any(n.startswith((".kb", ".git")) for n in rep2["deliverable_names"]))
    dest = os.path.join(d, "x"); os.mkdir(dest)
    r = subprocess.run([sys.executable, os.path.join(LIB, "kb_evaltool.py"), "extract", "--dest", dest],
                       stdin=open(rp, "rb"), capture_output=True, env=dict(os.environ, KB_ALLOW_ROOT_FOR_TESTS="1"))
    check("extract repack", json.loads(r.stdout)["ok"] and os.access(os.path.join(dest, "run.sh"), os.X_OK), r.stdout)

bad = tar_bytes([
    {"name":"link","type":"sym","target":"/etc/shadow"},
    {"name":"pipe","type":"fifo"},
    {"name":".claude/settings.json","data":b"{}"},
    {"name":"sub/AGENTS.md","data":b"x"},
    {"name":"../escape","data":b"x"},
    {"name":"Readme","data":b"a"}, {"name":"README","data":b"b"},
    {"name":unicodedata.normalize("NFD","café.txt"),"data":b"x"},
    {"name":"a:b","data":b"x"},
    {"name":"dup","data":b"1"}, {"name":"dup","data":b"2"},
    {"name":"deep/.kb/x","data":b"x"},
    {"name":"secret.txt","data":b"token KBCANARY-abc and sk-ant-oat01-ABCDEFGHIJKLMNOPQRSTUVWXYZ.zz"},
])
fp = hashlib.sha256(b"sk-ant-oat01-ABCDEFGHIJKLMNOPQRSTUVWXYZ").hexdigest()
rep = E.inspect_stream(io.BytesIO(bad), canaries=[("eval-dir", b"KBCANARY-abc")], fps={fp})
check("bad archive rejected", not rep["ok"])
check("nonregular listed", set(rep["nonregular"]) == {"link", "pipe"}, rep["nonregular"])
check("forbidden listed", set(rep["forbidden"]) == {".claude/settings.json", "sub/AGENTS.md"}, rep["forbidden"])
probs = {v["path"]: v["problems"] for v in rep["path_violations"]}
check("dotdot rejected", "dot_or_empty_component" in probs.get("../escape", []), probs)
check("case collision", "case_collision" in probs.get("README", []), probs)
check("non-NFC", any("not_nfc" in p for p in probs.values()), probs)
check("windows char", "windows_unsafe_char" in probs.get("a:b", []))
check("duplicate", "duplicate" in probs.get("dup", []))
check("nested .kb", "nested_meta_dir" in probs.get("deep/.kb/x", []))
check("canary hit", rep["canary_hits"] == ["eval-dir"])
check("secret fingerprint hit", rep["dlp_hits"] >= 1)

for raw, want in [
    (b'{"schema_version":"0.1","claim":"done","summary":"","limitations":[]}', "malformed"),
    (b'{"schema_version":"0.1","claim":"completed","summary":"","limitations":[],"x":1}', "malformed"),
    (b'{"schema_version":"0.1","claim":"completed","claim":"failed","summary":"","limitations":[]}', "malformed"),
    (b'{"schema_version":"0.1","claim":"partial","summary":"s","limitations":["a"]}', "valid"),
]:
    check("claim %s" % raw[:60], E.validate_claim(raw)[0] == want)

# canonical JSON / policy hash vector
pol = {"b": [1, 2, {"z": True, "a": None}], "a": "配置", "approval": {"x": 1}}
canon = E.canonical_json({k: v for k, v in pol.items() if k != "approval"})
print("VECTOR canonical_json =", canon.decode())
print("VECTOR policy_hash = sha256:" + hashlib.sha256(canon).hexdigest())
try:
    E.canonical_json({"f": 1.5}); check("float rejected", False)
except E.StrictJSONError:
    check("float rejected", True)
try:
    E.strict_loads('{"a": NaN}'); check("NaN rejected", False)
except E.StrictJSONError:
    check("NaN rejected", True)
print("VECTOR artifact_hash(empty) =", E.canonical_hash({}))
print("VECTOR artifact_hash(one file) =", E.canonical_hash({"a.txt": ("f", hashlib.sha256(b"hello\n").hexdigest())}))
print("VECTOR artifact_hash(dir+exec) =", E.canonical_hash({"bin": ("d", None), "bin/run": ("x", hashlib.sha256(b"#!/bin/sh\n").hexdigest())}))
print("FAILS", fails)
sys.exit(1 if fails else 0)
