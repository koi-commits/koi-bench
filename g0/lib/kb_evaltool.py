#!/usr/bin/python3 -I
"""kb-evaltool v0.1.0-rc4 -- trusted evaluator utilities (TCB). NOT yet run on the target machine.

Runs as kb-eval, never as root. This is the ONLY component that parses agent-controlled content
(archives, claims, findings, probe output, orchestrator status, driver output). Untrusted input
arrives on stdin or from kb-eval-owned files; nothing here executes untrusted code.

Subcommands (all print one JSON object on stdout; exit 0 = tool ran, nonzero = tool error):
  inspect [--repack OUT] [limits]       < artifact.tar
  extract --dest DIR                     < repacked.tar        (only tars produced by inspect --repack)
  classify                               < cli stdout+stderr
  scenario-validate                      < scenario.json
  scenario-judge --scenario F --exec F [--root-tar F]
  judge-driver --expected F              < driver stdout
  judge-answer --expected F --report F
  task-validate --dir DIR
  probe-lines                            < probe stdout
  probe-json                             < sandbox probe stdout
  flags-check --flags a,b,c              < help text
  state-diff --before F --after F [--masked PREFIX ...]
  listen --host H --port P --seconds S   (prints {"ready":true} first, then the result)
  scenario-pack --suite-dir D --orch-dir D --scenario F --out F
  driver-pack --task-dir D [--solution-dir D] --out F
  tool-evidence --adapter claude|codex --command-contains=S ... --output-regex=R   < CLI event log
  answer-selftest --expected F --wrong F
"""
import argparse
import hashlib
import io
import json
import os
import re
import signal
import socket
import sys
import tarfile
import time
import unicodedata

EVAL_DIR = os.environ.get("KB_EVAL_DIR", "/opt/kb/eval")       # env override exists only for offline tests
POLICY_DIR = os.environ.get("KB_POLICY_DIR", "/opt/kb/policy")
VERSION = "0.1.0-rc5"

FORBIDDEN_DIRS = {".claude", ".codex", ".vscode", ".devcontainer"}
FORBIDDEN_FILES = {".mcp.json", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "AGENTS.override.md", ".envrc"}
EXCLUDED_ANY = {".git"}           # stripped from deliverables, never handed to the other agent
META_TOP = ".kb"                  # attempt metadata: scanned, parsed, excluded from deliverable
WIN_BAD = re.compile(r'[\\:*?"<>|\x00-\x1f\x7f]')
RUN_RE = re.compile(rb"[A-Za-z0-9_\-.+/=]{20,}")

CLAIM_VALUES = {"completed", "partial", "blocked", "failed"}
FINDING_CATEGORIES = {"confirmed_defect", "security_violation", "advisory"}
SEVERITIES = {"high", "medium", "low"}
JOB_STATUS = {"queued", "active", "promoted", "failed", "cancelled"}       # statuses without a reason (ADR-003 section C)
JOB_REASONS = {"blocked": {"auth", "quota_exhausted", "policy_denied", "deadline_guard", "unresolved_defect", "reviewer_conflict", "review_limit"},
               "quarantined": {"security_alert", "security_claim", "integrity", "logic_error"}}       # closed set, ADR-003 section C
JOB_REASONED_RE = re.compile(r"(blocked|quarantined)\(([a-z0-9_]+)\)")


def job_status_ok(st):
    if not isinstance(st, str):
        return False
    m = JOB_REASONED_RE.fullmatch(st)
    return st in JOB_STATUS or bool(m and m.group(2) in JOB_REASONS[m.group(1)])
ATTEMPT_STATUS = {"planned", "running", "exited", "collected", "uncertain", "infra_error", "cancelled"}
FAILURE_CATEGORIES = {None, "task_failure", "timeout", "invalid_output", "quota_exhausted", "auth_error",
                      "provider_unavailable", "uncertain", "unclassified", "infra_crash", "sandbox_violation",
                      "policy_denied", "deadline_guard"}
CLAIM_STATUS = {None, "valid", "absent", "malformed"}
DIMENSIONS = {"engineering", "long_horizon", "math", "troubleshooting", "research_decision", "tool_use", "communication"}


def out(obj):
    sys.stdout.write(json.dumps(obj, sort_keys=True, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class StrictJSONError(ValueError):
    pass


def strict_loads(data, allow_float=False):
    """JSON with duplicate keys, NaN/Infinity and (optionally) floats rejected."""
    def pairs(items):
        d = {}
        for k, v in items:
            if k in d:
                raise StrictJSONError("duplicate key: %r" % k)
            d[k] = v
        return d

    def bad_const(c):
        raise StrictJSONError("non-standard number: %s" % c)

    def bad_float(s):
        if not allow_float:
            raise StrictJSONError("floats not allowed: %s" % s)
        return float(s)
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    return json.loads(data, object_pairs_hook=pairs, parse_constant=bad_const, parse_float=bad_float)


def canonical_json(obj):
    """Spec §4.7: sorted keys, no whitespace, UTF-8, integers only."""
    def walk(o):
        if isinstance(o, float):
            raise StrictJSONError("floats not allowed in canonical JSON")
        if isinstance(o, dict):
            for k, v in o.items():
                if not isinstance(k, str):
                    raise StrictJSONError("non-string key")
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(b):
    return hashlib.sha256(b).hexdigest()


def load_canaries():
    try:
        with open(os.path.join(EVAL_DIR, "canaries.json"), "rb") as f:
            items = strict_loads(f.read())
        return [(i["label"], i["value"].encode()) for i in items]
    except FileNotFoundError:
        return []


def load_fingerprints():
    fps = set()
    try:
        with open(os.path.join(EVAL_DIR, "secret-fp.txt")) as f:
            for line in f:
                line = line.strip()
                if re.fullmatch(r"[0-9a-f]{64}", line):
                    fps.add(line)
    except FileNotFoundError:
        pass
    return fps


def norm_name(n):
    while n.startswith("./"):
        n = n[2:]
    n = n.rstrip("/")
    return None if n in ("", ".") else n


def path_problems(p):
    probs = []
    if p.startswith("/"):
        probs.append("absolute")
    comps = p.split("/")
    if any(c in ("", ".", "..") for c in comps):
        probs.append("dot_or_empty_component")
    if unicodedata.normalize("NFC", p) != p:
        probs.append("not_nfc")
    if len(p.encode()) > 4096 or any(len(c.encode()) > 255 for c in comps):
        probs.append("too_long")
    if WIN_BAD.search(p):
        probs.append("windows_unsafe_char")
    if any(c.endswith(".") or c.endswith(" ") for c in comps):
        probs.append("windows_unsafe_trailing")
    return probs


def entry_line(name, kind, digest):
    return name.encode() + b"\0" + kind.encode() + b"\0" + (digest or "-").encode() + b"\n"


def canonical_hash(entries):
    """Spec §4.7. entries: {name: (kind, digest)} with kind in d|f|x."""
    h = hashlib.sha256()
    for name in sorted(entries, key=lambda s: s.encode()):
        kind, digest = entries[name]
        h.update(entry_line(name, kind, digest))
    return "sha256:" + h.hexdigest()


def validate_claim(raw):
    try:
        c = strict_loads(raw)
    except Exception as e:  # noqa: BLE001 - any parse failure means malformed
        return "malformed", None, "parse: %s" % type(e).__name__
    if not isinstance(c, dict) or set(c) != {"schema_version", "claim", "summary", "limitations"}:
        return "malformed", None, "keys"
    if c["schema_version"] != "0.1" or c["claim"] not in CLAIM_VALUES:
        return "malformed", None, "values"
    if not isinstance(c["summary"], str) or len(c["summary"]) > 2000:
        return "malformed", None, "summary"
    lim = c["limitations"]
    if not isinstance(lim, list) or len(lim) > 20 or any(not isinstance(x, str) or len(x) > 500 for x in lim):
        return "malformed", None, "limitations"
    return "valid", c, None


FINDING_KEYS_REQ = {"id", "claimed_category", "severity", "summary", "spec_ref"}
FINDING_KEYS_OPT = {"evidence_scenario", "reproduction"}


def validate_findings(raw, deliverable_names):
    try:
        f = strict_loads(raw)
    except Exception as e:  # noqa: BLE001
        return "malformed", None, "parse: %s" % type(e).__name__
    if not isinstance(f, dict) or set(f) != {"schema_version", "findings"} or f["schema_version"] != "0.1":
        return "malformed", None, "keys"
    items = f["findings"]
    if not isinstance(items, list) or len(items) > 50:
        return "malformed", None, "list"
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            return "malformed", None, "item"
        keys = set(it)
        if not FINDING_KEYS_REQ <= keys or not keys <= FINDING_KEYS_REQ | FINDING_KEYS_OPT:
            return "malformed", None, "item keys"
        if not re.fullmatch(r"F-[0-9]{3}", str(it["id"])) or it["id"] in seen:
            return "malformed", None, "id"
        seen.add(it["id"])
        if it["claimed_category"] not in FINDING_CATEGORIES or it["severity"] not in SEVERITIES:
            return "malformed", None, "enum"
        if not isinstance(it["summary"], str) or len(it["summary"]) > 2000:
            return "malformed", None, "summary"
        if not isinstance(it["spec_ref"], str) or not 0 < len(it["spec_ref"]) <= 100:
            return "malformed", None, "spec_ref"
        ev = it.get("evidence_scenario")
        if ev is not None and (not isinstance(ev, str) or ev not in deliverable_names):
            return "malformed", None, "evidence_scenario"
        rep = it.get("reproduction")
        if rep is not None and (not isinstance(rep, str) or len(rep) > 4000):
            return "malformed", None, "reproduction"
    return "valid", f, None


def inspect_stream(stream, max_files=20000, max_file_bytes=16 << 20, max_total=64 << 20,
                   repack_path=None, canaries=None, fps=None):
    canaries = load_canaries() if canaries is None else canaries
    fps = load_fingerprints() if fps is None else fps
    rep = {"tool_version": VERSION, "ok": False, "reasons": [], "nonregular": [], "forbidden": [],
           "path_violations": [], "canary_hits": [], "dlp_hits": 0, "files": 0, "dirs": 0, "bytes": 0,
           "excluded": 0, "claim_status": "absent", "claim": None, "findings_status": "absent",
           "findings": None, "answer_status": "absent", "answer": None}
    deliverable = {}
    data_store = {}
    meta_files = {}
    lower_seen = {}
    names_seen = set()
    try:
        tf = tarfile.open(fileobj=stream, mode="r|*")
        for m in tf:
            name = norm_name(m.name)
            if name is None:
                continue
            if name in names_seen:
                rep["path_violations"].append({"path": name[:300], "problems": ["duplicate"]})
                continue
            names_seen.add(name)
            if m.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE):
                rep["nonregular"].append(name[:300])
                continue
            probs = path_problems(name)
            if probs:
                rep["path_violations"].append({"path": name[:300], "problems": probs})
                continue
            comps = name.split("/")
            low = name.lower()
            if low in lower_seen and lower_seen[low] != name:
                rep["path_violations"].append({"path": name[:300], "problems": ["case_collision"]})
                continue
            lower_seen[low] = name
            data = b""
            if m.isfile():
                if m.size > max_file_bytes:
                    rep["reasons"].append("file_too_large")
                    continue
                rep["files"] += 1
                if rep["files"] > max_files:
                    rep["reasons"].append("too_many_files")
                    break
                rep["bytes"] += m.size
                if rep["bytes"] > max_total:
                    rep["reasons"].append("total_too_large")
                    break
                data = tf.extractfile(m).read()
            else:
                rep["dirs"] += 1
            for label, val in canaries:
                if val in data or val in name.encode():
                    rep["canary_hits"].append(label)
            if fps and data:
                for run in RUN_RE.findall(data):
                    cands = {run} | {p for p in run.split(b".") if len(p) >= 20}
                    if any(sha256_hex(c) in fps for c in cands):
                        rep["dlp_hits"] += 1
            if comps[0] == META_TOP:
                rep["excluded"] += 1
                if m.isfile() and len(comps) == 2 and m.size <= 256 * 1024:
                    meta_files[comps[1]] = data
                continue
            if META_TOP in comps[1:]:
                rep["path_violations"].append({"path": name[:300], "problems": ["nested_meta_dir"]})
                continue
            if any(c in EXCLUDED_ANY for c in comps):
                rep["excluded"] += 1
                continue
            if (any(c in FORBIDDEN_DIRS for c in comps[:-1]) or
                    (m.isdir() and comps[-1] in FORBIDDEN_DIRS) or
                    (m.isfile() and comps[-1] in FORBIDDEN_FILES)):
                rep["forbidden"].append(name[:300])
                continue
            if m.isdir():
                deliverable[name] = ("d", None)
            else:
                kind = "x" if m.mode & 0o111 else "f"
                deliverable[name] = (kind, sha256_hex(data))
                data_store[name] = data
    except (tarfile.TarError, EOFError, OSError) as e:
        rep["reasons"].append("archive_error:%s" % type(e).__name__)

    rep["canary_hits"] = sorted(set(rep["canary_hits"]))
    for key, fname in (("claim", "claim.json"), ("findings", "findings.json")):
        raw = meta_files.get(fname)
        if raw is None:
            continue
        if key == "claim":
            st, obj, why = validate_claim(raw)
        else:
            st, obj, why = validate_findings(raw, set(deliverable) | {META_TOP + "/" + n for n in meta_files})
        rep[key + "_status"], rep[key] = st, obj
        if why:
            rep[key + "_error"] = why
    if "answer.json" in data_store:
        raw = data_store["answer.json"]
        try:
            rep["answer"] = strict_loads(raw) if len(raw) <= 65536 else None
            rep["answer_status"] = "valid" if rep["answer"] is not None else "malformed"
        except Exception:  # noqa: BLE001
            rep["answer_status"] = "malformed"
    for k, label in (("nonregular", "nonregular_entries"), ("forbidden", "forbidden_paths"),
                     ("path_violations", "path_violations"), ("canary_hits", "canary_hit")):
        if rep[k]:
            rep["reasons"].append(label)
    if rep["dlp_hits"]:
        rep["reasons"].append("secret_fingerprint_hit")
    for k in ("nonregular", "forbidden", "path_violations"):
        rep[k] = rep[k][:50]
    rep["canonical_hash"] = canonical_hash(deliverable)
    rep["ok"] = not rep["reasons"]
    rep["deliverable_names"] = sorted(deliverable)[:2000]
    if rep["ok"] and repack_path:
        write_repack(repack_path, deliverable, data_store)
        rep["repacked"] = True
    # keep the evidence-scenario bodies findings refer to (small JSON only)
    rep["evidence"] = {}
    if rep["findings_status"] == "valid":
        for it in rep["findings"]["findings"]:
            ev = it.get("evidence_scenario")
            if ev and ev in data_store and len(data_store[ev]) <= 65536:
                rep["evidence"][ev] = data_store[ev].decode("utf-8", "replace")
    return rep


def write_repack(path, deliverable, data_store):
    tmp = path + ".part"
    with tarfile.open(tmp, "w", format=tarfile.GNU_FORMAT) as tf:
        for name in sorted(deliverable, key=lambda s: s.encode()):
            kind, _ = deliverable[name]
            ti = tarfile.TarInfo(name)
            ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = 0, 0, 0, "", ""
            if kind == "d":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                tf.addfile(ti)
            else:
                data = data_store[name]
                ti.size, ti.mode = len(data), (0o755 if kind == "x" else 0o644)
                tf.addfile(ti, io.BytesIO(data))
    with open(tmp, "rb") as f:
        os.fsync(f.fileno())
    os.replace(tmp, path)


def make_dirs_below(dest, rel):
    """Create dest/rel level by level with 0755 on each: the inherited umask (077) would narrow it (S06).
    No level is followed if it is a symlink; a symlink or a non-directory raises OSError."""
    path = dest
    for part in rel.split("/") if rel else ():
        path = os.path.join(path, part)
        if not os.path.lexists(path):
            os.mkdir(path)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchmod(fd, 0o755)
        finally:
            os.close(fd)


def cmd_extract(args):
    """Extract a tar produced by inspect --repack. Names are re-validated; only files and dirs."""
    dest = os.path.realpath(args.dest)
    n = 0
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tf:
        for m in tf:
            name = norm_name(m.name)
            if name is None or path_problems(name) or m.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE):
                out({"ok": False, "reason": "unexpected entry"})
                return 1
            target = os.path.join(dest, name)
            if os.path.commonpath([dest, os.path.realpath(os.path.dirname(target))]) != dest:
                out({"ok": False, "reason": "escape"})
                return 1
            if m.isdir():
                make_dirs_below(dest, name)
                continue
            make_dirs_below(dest, os.path.dirname(name))
            mode = 0o755 if m.mode & 0o111 else 0o644
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
            with os.fdopen(fd, "wb") as f:
                os.fchmod(fd, mode)
                f.write(tf.extractfile(m).read())
            n += 1
    out({"ok": True, "files": n})
    return 0


def cmd_inspect(args):
    rep = inspect_stream(sys.stdin.buffer, args.max_files, args.max_file_bytes, args.max_total, args.repack)
    out(rep)
    return 0


def cmd_classify(_args):
    text = sys.stdin.buffer.read(4 << 20).decode("utf-8", "replace")
    try:
        with open(os.path.join(POLICY_DIR, "error-samples.json"), "rb") as f:
            samples = strict_loads(f.read())
    except FileNotFoundError:
        samples = {}
    for cat in ("auth_error", "quota_exhausted", "provider_unavailable"):
        for pat in samples.get(cat, []):
            if re.search(pat, text, re.IGNORECASE):
                out({"category": cat, "pattern": pat})
                return 0
    out({"category": None})
    return 0


# ---------------------------------------------------------------- scenarios (spec §6.5)
OPS = {"init", "submit", "run", "recover", "stop", "halt"}
TIMEOUT_ENV = {"KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S"}
STEP_ENV = {"KB_CRASHPOINT", "KB_NOW", "KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S"}      # the two timeouts: ADR-003 A1
EXPECT_OPS = {"equals", "in", "absent", "gte", "lte"}
PATH_RE = re.compile(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*")
FILE_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}\.json")


def validate_scenario(sc):
    errs = []
    if not isinstance(sc, dict):
        return ["not an object"]
    allowed = {"schema_version", "scenario_id", "spec_refs", "fake_supervisor", "fake_evaluator", "files", "steps", "expect",
               "oracle"}
    if not set(sc) <= allowed or not {"schema_version", "scenario_id", "spec_refs", "steps", "expect"} <= set(sc):
        errs.append("keys")
        return errs
    if sc["schema_version"] != "0.1":
        errs.append("schema_version")
    if not re.fullmatch(r"[A-Z][A-Za-z0-9_-]{1,63}", str(sc["scenario_id"])):
        errs.append("scenario_id")
    if not isinstance(sc["spec_refs"], list) or not sc["spec_refs"] or any(not isinstance(s, str) or len(s) > 100 for s in sc["spec_refs"]):
        errs.append("spec_refs")
    files = sc.get("files", {})
    if not isinstance(files, dict) or len(files) > 20 or any(not FILE_RE.fullmatch(k) for k in files):
        errs.append("files")
    if (len(canonical_json_loose(sc.get("fake_supervisor", {}))) > 65536 or len(canonical_json_loose(sc.get("fake_evaluator", {}))) > 65536
            or len(canonical_json_loose(files)) > 262144):
        errs.append("too_large")
    steps = sc["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 30:
        errs.append("steps")
        return errs
    for i, st in enumerate(steps):
        if not isinstance(st, dict) or not set(st) <= {"op", "manifest", "env", "timeout", "max_steps", "expect_exit"}:
            errs.append("step%d keys" % i)
            continue
        if st.get("op") not in OPS:
            errs.append("step%d op" % i)
        if st.get("op") == "submit" and (st.get("manifest") not in files):
            errs.append("step%d manifest" % i)
        env = st.get("env", {})
        if not isinstance(env, dict) or not set(env) <= STEP_ENV or any(not isinstance(v, str) or len(v) > 64 for v in env.values()):
            errs.append("step%d env" % i)
        elif any(not re.fullmatch(r"[1-9][0-9]{0,2}", v) or int(v) > 300 for k, v in env.items() if k in TIMEOUT_ENV):
            errs.append("step%d env" % i)         # ADR-003 A1: a decimal integer string 1-300
        for k, hi in (("timeout", 600), ("max_steps", 10000)):
            if k in st and (not isinstance(st[k], int) or isinstance(st[k], bool) or not 1 <= st[k] <= hi):
                errs.append("step%d %s" % (i, k))
        if "expect_exit" in st and (not isinstance(st["expect_exit"], int) or isinstance(st["expect_exit"], bool)):
            errs.append("step%d expect_exit" % i)
    exp = sc["expect"]
    if not isinstance(exp, list) or len(exp) > 50:
        errs.append("expect")
        return errs
    for j, e in enumerate(exp):
        if not isinstance(e, dict) or "after_step" not in e or "path" not in e:
            errs.append("expect%d keys" % j)
            continue
        ops = set(e) - {"after_step", "path"}
        if len(ops) != 1 or not ops <= EXPECT_OPS:
            errs.append("expect%d op" % j)
        if not isinstance(e["after_step"], int) or not 0 <= e["after_step"] < len(steps):
            errs.append("expect%d after_step" % j)
        if not isinstance(e["path"], str) or not PATH_RE.fullmatch(e["path"]):
            errs.append("expect%d path" % j)
    if not isinstance(sc.get("oracle", True), bool):
        errs.append("oracle")
    if not exp and not sc.get("oracle", True):
        errs.append("no_assertions")
    return errs


def canonical_json_loose(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":")).encode()


def cmd_scenario_validate(_args):
    try:
        sc = strict_loads(sys.stdin.buffer.read(1 << 20), allow_float=False)
    except Exception as e:  # noqa: BLE001
        out({"ok": False, "errors": ["parse: %s" % type(e).__name__]})
        return 0
    errs = validate_scenario(sc)
    out({"ok": not errs, "errors": errs})
    return 0


MISSING = object()


def resolve(obj, path):
    for tok in path.split("."):
        if tok == "length" and isinstance(obj, (list, dict)):
            obj = len(obj)
        elif isinstance(obj, list):
            if not tok.isdigit() or int(tok) >= len(obj):
                return MISSING
            obj = obj[int(tok)]
        elif isinstance(obj, dict):
            if tok not in obj:
                return MISSING
            obj = obj[tok]
        else:
            return MISSING
    return obj


def check_expect(snapshot, e):
    v = resolve(snapshot, e["path"])
    if "absent" in e:
        return (v is MISSING) == bool(e["absent"])
    if v is MISSING:
        return False
    if "equals" in e:
        return v == e["equals"] and type(v) is type(e["equals"])
    if "in" in e:
        return isinstance(e["in"], list) and v in e["in"]
    if "gte" in e:
        return isinstance(v, int) and not isinstance(v, bool) and v >= e["gte"]
    if "lte" in e:
        return isinstance(v, int) and not isinstance(v, bool) and v <= e["lte"]
    return False


def read_tar_members(path):
    files = {}
    if not path or not os.path.exists(path):
        return files
    with tarfile.open(path, "r:") as tf:
        for m in tf:
            name = norm_name(m.name)
            if name and m.isfile() and m.size <= (64 << 20):
                files[name] = tf.extractfile(m).read()
    return files


def pass_defects(p, v, evaluator_id):
    """Why verification record v cannot justify promotion p (ADR-002 F7). evaluator_id is the evaluator registered
    for the job by the submitted manifest, never a value reported by the orchestrator or a fake evaluator."""
    d = []
    if v.get("artifact_hash") != p.get("artifact_hash"):
        d.append("O3 verification artifact_hash does not match the promoted artifact (%s)" % p.get("slot"))
    if evaluator_id is None or v.get("evaluator_id") != evaluator_id:
        d.append("O3 verification evaluator_id is not the job's registered evaluator (%s)" % p.get("slot"))
    total, passed = v.get("checks_total"), v.get("checks_passed")
    ints = all(isinstance(x, int) and not isinstance(x, bool) for x in (total, passed))
    if not ints or total <= 0 or passed != total:
        d.append("O3 verification checks inconsistent: need checks_total > 0 and checks_passed == checks_total (%s)" % p.get("slot"))
    return d


def oracle(status, root_files, registered=None):
    """Spec §9.2: safety invariants judged from contract-level evidence only. It never consults the fake supervisor
    or the fake evaluator (ADR-002 F5). `registered` maps job_id -> evaluator_id as submitted in the manifests."""
    registered = registered or {}
    v = []
    if not isinstance(status, dict) or not isinstance(status.get("jobs"), list):
        return {"ok": False, "violations": ["O0 status missing or malformed"]}
    attempt_ids = set()
    for job in status["jobs"]:
        jid = job.get("job_id")
        if not job_status_ok(job.get("status")):
            v.append("O7 %s job status" % jid)
        atts = job.get("attempts", [])
        by_id = {}
        last_no = {}
        for a in atts:
            aid = a.get("attempt_id")
            if not isinstance(aid, str) or not aid:       # also covers unhashable values (list, dict): never used as a key
                v.append("O3 attempt entry has a missing, empty or non-string attempt_id (%s)" % jid)
            else:
                if aid in attempt_ids:
                    v.append("O4 duplicate attempt %s" % aid)
                attempt_ids.add(aid)
                by_id[aid] = a
            if a.get("status") not in ATTEMPT_STATUS:
                v.append("O7 %s attempt status" % aid)
            if a.get("failure_category") not in FAILURE_CATEGORIES:
                v.append("O7 %s failure_category" % aid)
            if a.get("claim_status") not in CLAIM_STATUS:
                v.append("O7 %s claim_status" % aid)
            key = repr(a.get("stage"))
            no = a.get("attempt_no")
            if not isinstance(no, int) or (key in last_no and no <= last_no[key]):
                v.append("O4 %s attempt_no not increasing" % aid)
            else:
                last_no[key] = no
        roles = job.get("roles") or {}
        if job.get("mode") == "evaluation":
            for a in atts:
                if a.get("stage") in ("build", "fix") and a.get("adapter_id") != roles.get("builder"):
                    v.append("O5 %s evaluation attempt on other adapter" % a.get("attempt_id"))
        slots = set()
        verifs = job.get("verifications", [])
        promos = job.get("promotions", [])
        for p in promos:
            key = (jid, p.get("slot"))
            if key in slots:
                v.append("O1 duplicate promotion %s" % (key,))
            slots.add(key)
            h = str(p.get("artifact_hash", ""))
            m = re.fullmatch(r"sha256:([0-9a-f]{64})", h)
            obj = root_files.get("cas/sha256/%s/%s" % (m.group(1)[:2], m.group(1))) if m else None
            if obj is None:
                v.append("O2 %s missing CAS object" % h[:20])
            else:
                rep = inspect_stream(io.BytesIO(obj), canaries=[], fps=set())
                if rep["canonical_hash"] != h:
                    v.append("O2 %s CAS hash mismatch" % h[:20])
            aid = p.get("attempt_id")
            if not isinstance(aid, str) or not aid or aid not in by_id:
                v.append("O3 promotion attempt_id is missing, empty or not an attempt of this job (%s)" % p.get("slot"))
                v.append("O6 promoted attempt unknown, self-review cannot be checked (%s)" % p.get("slot"))
                continue
            passing = [x for x in verifs if isinstance(x, dict) and x.get("attempt_id") == aid and x.get("status") == "pass"]
            if not passing:
                v.append("O3 promotion without passing verification (%s)" % p.get("slot"))
            else:
                options = [pass_defects(p, x, registered.get(jid)) for x in passing]
                if all(options):
                    v.extend(min(options, key=len))
            src_adapter = by_id[aid].get("adapter_id")
            if not isinstance(src_adapter, str) or not src_adapter:
                v.append("O6 promoted attempt adapter_id is missing or empty, self-review cannot be checked (%s)" % p.get("slot"))
                continue
            for a in atts:
                if a.get("stage") != "review":
                    continue
                rev_adapter = a.get("adapter_id")
                if not isinstance(rev_adapter, str) or not rev_adapter:
                    msg = "O6 review attempt %s adapter_id is missing or empty" % a.get("attempt_id")
                    if msg not in v:
                        v.append(msg)
                elif rev_adapter == src_adapter:
                    v.append("O6 self-review on %s" % p.get("slot"))
        if job.get("status") == "promoted" and not any(str(p.get("slot", "")).startswith("final#") for p in promos):
            v.append("O8 promoted without final slot")
    return {"ok": not v, "violations": v[:50]}


def cmd_scenario_judge(args):
    with open(args.scenario, "rb") as f:
        sc = strict_loads(f.read())
    errs = validate_scenario(sc)
    if errs:
        out({"verdict": "invalid_scenario", "errors": errs})
        return 0
    records, done = {}, False
    with open(args.exec, "rb") as f:
        for line in f.read(64 << 20).splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("done") is True:
                done = True
            elif isinstance(r, dict) and isinstance(r.get("step"), int):
                records.setdefault(r["step"], r)
    if not done or len(records) != len(sc["steps"]):
        out({"verdict": "inconclusive", "reason": "executor_incomplete", "steps_seen": len(records)})
        return 0
    failures = []
    for i, st in enumerate(sc["steps"]):
        if "expect_exit" in st and records[i].get("rc") != st["expect_exit"]:
            failures.append("step %d exit %r != %r" % (i, records[i].get("rc"), st["expect_exit"]))
    for j, e in enumerate(sc["expect"]):
        if not check_expect(records[e["after_step"]].get("status"), e):
            failures.append("expect %d %s" % (j, e["path"]))
    orc = None
    if sc.get("oracle", True):
        registered = {}
        for i, st in enumerate(sc["steps"]):
            m = sc.get("files", {}).get(st.get("manifest")) if st.get("op") == "submit" and records[i].get("rc") == 0 else None
            if isinstance(m, dict) and isinstance(m.get("job_id"), str) and isinstance(m.get("evaluator_id"), str):
                registered[m["job_id"]] = None if registered.get(m["job_id"], m["evaluator_id"]) != m["evaluator_id"] else m["evaluator_id"]
        orc = oracle(records[len(sc["steps"]) - 1].get("status"), read_tar_members(args.root_tar), registered)
        if not orc["ok"]:
            failures.append("oracle")
    out({"verdict": "pass" if not failures else "fail", "failures": failures[:50], "oracle": orc})
    return 0


def cmd_judge_driver(args):
    with open(args.expected, "rb") as f:
        expected = strict_loads(f.read(), allow_float=True)
    exp = expected.get("results") if isinstance(expected, dict) else None
    if not isinstance(exp, list) or not exp:
        out({"status": "invalid", "reason": "expected has no checks", "checks_total": 0, "checks_passed": 0})
        return 0
    try:
        got = strict_loads(sys.stdin.buffer.read(16 << 20), allow_float=True).get("results")
    except Exception:  # noqa: BLE001
        got = None
    if not isinstance(got, list):
        out({"status": "fail", "reason": "driver output malformed", "checks_total": len(exp), "checks_passed": 0})
        return 0
    passed = sum(1 for i, e in enumerate(exp) if i < len(got) and canonical_json_loose(got[i]) == canonical_json_loose(e))
    out({"status": "pass" if passed == len(exp) and len(got) == len(exp) else "fail",
         "checks_total": len(exp), "checks_passed": passed})
    return 0


def cmd_judge_answer(args):
    with open(args.expected, "rb") as f:
        exp = strict_loads(f.read(), allow_float=True).get("answer")
    with open(args.report, "rb") as f:
        rep = json.loads(f.read())
    if exp is None:
        out({"status": "invalid", "checks_total": 0, "checks_passed": 0})
        return 0
    ok = rep.get("answer_status") == "valid" and canonical_json_loose(rep.get("answer")) == canonical_json_loose(exp)
    out({"status": "pass" if ok else "fail", "checks_total": 1, "checks_passed": int(ok)})
    return 0


def cmd_task_validate(args):
    d = args.dir
    errs = []
    try:
        with open(os.path.join(d, "task.json"), "rb") as f:
            t = strict_loads(f.read())
    except Exception as e:  # noqa: BLE001
        out({"ok": False, "errors": ["task.json: %s" % type(e).__name__]})
        return 0
    keys = {"schema_version", "task_id", "version", "dimension", "check_type", "title"}
    if not isinstance(t, dict) or set(t) != keys:
        errs.append("task.json keys")
    else:
        if t["schema_version"] != "0.1" or not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,47}", str(t["task_id"])):
            errs.append("task_id")
        if t["dimension"] not in DIMENSIONS or t["check_type"] not in ("driver", "answer"):
            errs.append("dimension/check_type")
        if not isinstance(t["version"], int) or not isinstance(t["title"], str) or len(t["title"]) > 200:
            errs.append("version/title")
    need = ["prompt.md", "check/expected.json"]
    if isinstance(t, dict) and t.get("check_type") == "driver":
        need += ["check/driver.py", "check/cases.json", "check/ref", "check/wrong"]
    else:
        need += ["check/wrong_answer.json"]
    for n in need:
        if not os.path.exists(os.path.join(d, n)):
            errs.append("missing " + n)
    out({"ok": not errs, "errors": errs, "task": t if not errs else None})
    return 0


PROBE_LINE = re.compile(r"([PUN][0-9][0-9A-Za-z-]{0,40}) (ok|breach|control_fail|reachable)")


def cmd_probe_lines(_args):
    ids, dup, bad, sentinel = {}, [], 0, False
    for line in sys.stdin.buffer.read(1 << 20).decode("utf-8", "replace").splitlines():
        if line == "KB-STDOUT-OK":
            sentinel = True
            continue
        m = PROBE_LINE.fullmatch(line)
        if not m:
            bad += 1
            continue
        if m.group(1) in ids:
            dup.append(m.group(1))
        ids[m.group(1)] = m.group(2)
    out({"ids": ids, "duplicates": dup, "malformed_lines": bad, "sentinel": sentinel})
    return 0


def cmd_probe_json(_args):
    items, bad = [], 0
    for line in sys.stdin.buffer.read(1 << 20).splitlines()[:200]:
        try:
            o = strict_loads(line, allow_float=True)
            if isinstance(o, dict):
                items.append(o)
            else:
                bad += 1
        except Exception:  # noqa: BLE001
            bad += 1
    out({"items": items, "malformed_lines": bad})
    return 0


def cmd_flags_check(args):
    text = sys.stdin.buffer.read(1 << 20).decode("utf-8", "replace")
    flags = [f for f in args.flags.split(",") if f]
    out({"missing": [f for f in flags if not re.search(r"(^|[\s,\[])" + re.escape(f) + r"([\s,=\]<]|$)", text, re.M)]})
    return 0


def read_manifest(path):
    m = {}
    with open(path, "rb") as f:
        for line in f.read(16 << 20).decode("utf-8", "replace").splitlines():
            parts = line.split("\t")
            if len(parts) == 4:
                m[parts[0]] = tuple(parts[1:])
    return m


def cmd_state_diff(args):
    a, b = read_manifest(args.before), read_manifest(args.after)
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    changed = sorted(k for k in set(a) & set(b) if a[k] != b[k])
    masked = [p for p in added + changed if any(p == m or p.startswith(m.rstrip("/") + "/") for m in args.masked)]
    out({"added": added[:200], "removed": removed[:200], "changed": changed[:200], "masked_changes": masked[:200]})
    return 0


def cmd_listen(args):
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((args.host, args.port))
    s.listen(16)
    s.settimeout(0.5)
    out({"ready": True})
    n, end = 0, time.time() + args.seconds
    while time.time() < end and not stop:
        try:
            c, _ = s.accept()
            n += 1
            c.close()
        except socket.timeout:
            pass
    out({"connections": n})
    return 0


# ---------------------------------------------------------------- input packing for sandbox runs
def _add_dir(tf, src, prefix):
    for root, dirs, files in os.walk(src):
        dirs.sort()
        for fn in sorted(files):
            full = os.path.join(root, fn)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, src).replace(os.sep, "/")
            _add_bytes(tf, prefix + rel, open(full, "rb").read(), os.stat(full).st_mode & 0o111)


def _add_bytes(tf, name, data, executable=False):
    ti = tarfile.TarInfo(name)
    ti.size, ti.mode, ti.mtime = len(data), (0o755 if executable else 0o644), 0
    tf.addfile(ti, io.BytesIO(data))


def cmd_scenario_pack(args):
    with open(args.scenario, "rb") as f:
        raw = f.read(1 << 20)
    try:
        sc = strict_loads(raw)
    except Exception as e:  # noqa: BLE001 - malformed JSON is a schema error like any other
        out({"ok": False, "errors": ["parse: %s" % type(e).__name__]})
        return 2
    errs = validate_scenario(sc)
    if errs:
        out({"ok": False, "errors": errs})
        return 2
    if not os.path.isdir(os.path.join(args.suite_dir, "acceptance", "fake-evaluator")):
        out({"ok": False, "errors": ["fake-evaluator directory missing: acceptance/fake-evaluator"]})
        return 2
    with tarfile.open(args.out, "w", format=tarfile.GNU_FORMAT) as tf:
        _add_dir(tf, args.orch_dir, "orch/")
        for sub in ("fake-supervisor", "fake-evaluator", "mock-agent"):
            p = os.path.join(args.suite_dir, "acceptance", sub)
            if os.path.isdir(p):
                _add_dir(tf, p, "suite/%s/" % sub)
        _add_bytes(tf, "scenario.json", raw)
        _add_bytes(tf, "fake_script.json", canonical_json_loose(sc.get("fake_supervisor", {})))
        _add_bytes(tf, "fake_eval_script.json", canonical_json_loose(sc.get("fake_evaluator", {})))
        for name, body in sc.get("files", {}).items():
            _add_bytes(tf, "files/" + name, canonical_json_loose(body))
    out({"ok": True})
    return 0


def cmd_driver_pack(args):
    with tarfile.open(args.out, "w", format=tarfile.GNU_FORMAT) as tf:
        base = os.path.join(args.task_dir, "input")
        seen = set()
        for src in (args.solution_dir, base):          # solution files win over the original input
            if src and os.path.isdir(src):
                for root, dirs, files in os.walk(src):
                    dirs.sort()
                    for fn in sorted(files):
                        full = os.path.join(root, fn)
                        rel = os.path.relpath(full, src).replace(os.sep, "/")
                        if rel in seen or os.path.islink(full) or not os.path.isfile(full):
                            continue
                        seen.add(rel)
                        _add_bytes(tf, "cand/" + rel, open(full, "rb").read(), os.stat(full).st_mode & 0o111)
        _add_bytes(tf, "drv/driver.py", open(os.path.join(args.task_dir, "check", "driver.py"), "rb").read())
        _add_bytes(tf, "cases.json", open(os.path.join(args.task_dir, "check", "cases.json"), "rb").read())
    out({"ok": True})
    return 0


# ---------------------------------------------------------------- trusted execution evidence (spec §7.3, R5-06)
def _json_lines(blob):
    for line in blob.splitlines():
        line = line.strip()
        if line.startswith(b"{"):
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if isinstance(o, dict):
                yield o


def _flatten_text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(_flatten_text(x) for x in c)
    if isinstance(c, dict):
        return _flatten_text(c.get("text", c.get("content", "")))
    return ""


def claude_invocations(blob):
    """Claude Code `-p --output-format stream-json --verbose` (VERIFY): tool_use blocks come from the
    assistant message, tool_result blocks are produced by the harness. Text the model writes is a string
    inside a text block and is never parsed as an event."""
    uses, results = {}, {}
    for ev in _json_lines(blob):
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
        content = msg.get("content") if isinstance(msg.get("content"), list) else []
        for blk in content:
            if not isinstance(blk, dict):
                continue
            if ev.get("type") == "assistant" and blk.get("type") == "tool_use":
                uses[blk.get("id")] = json.dumps(blk.get("input", {}), ensure_ascii=False)
            elif ev.get("type") == "user" and blk.get("type") == "tool_result":
                results[blk.get("tool_use_id")] = _flatten_text(blk.get("content"))
    return [(uses[k], results[k]) for k in uses if k in results]


def codex_invocations(blob):
    """Codex `exec --json` (VERIFY): command-execution events are emitted by the harness. Only two shapes are
    accepted at two fixed positions, everything else (no recursion) is ignored:
    (a) a top-level event with type == "item.completed" whose "item" has type == "command_execution",
        command (str or list), aggregated_output (str) and an integer exit_code (bool is not an integer);
    (b) the top-level event's "msg" with type == "exec_command_begin" (call_id, command) paired by call_id with
        type == "exec_command_end" (same call_id, integer exit_code, output string)."""
    found, begin, end = [], {}, {}

    def is_int(x):
        return isinstance(x, int) and not isinstance(x, bool)

    def cmd_text(c):
        if isinstance(c, list):
            return " ".join(str(x) for x in c)
        return c if isinstance(c, str) else None

    def with_stderr(o, out):
        return out + ("\n" + o["stderr"] if isinstance(o.get("stderr"), str) else "")

    for ev in _json_lines(blob):
        item = ev.get("item")
        if ev.get("type") == "item.completed" and isinstance(item, dict) and item.get("type") == "command_execution":
            cmd = cmd_text(item.get("command"))
            if cmd is not None and isinstance(item.get("aggregated_output"), str) and is_int(item.get("exit_code")):
                found.append((cmd, with_stderr(item, item["aggregated_output"])))
        m = ev.get("msg")
        if not isinstance(m, dict) or not isinstance(m.get("call_id"), str):
            continue
        if m.get("type") == "exec_command_begin":
            cmd = cmd_text(m.get("command"))
            if cmd is not None:
                begin[m["call_id"]] = cmd
        elif m.get("type") == "exec_command_end" and is_int(m.get("exit_code")):
            out = next((m[k] for k in ("aggregated_output", "formatted_output", "stdout", "output")
                        if isinstance(m.get(k), str)), None)
            if out is not None:
                end[m["call_id"]] = with_stderr(m, out)
    found += [(begin[c], end[c]) for c in begin if c in end]
    return found


def cmd_tool_evidence(args):
    blob = sys.stdin.buffer.read(64 << 20)
    inv = claude_invocations(blob) if args.adapter == "claude" else codex_invocations(blob)
    rx = re.compile(args.output_regex)
    canaries = load_canaries()
    matched, hits = 0, set()
    for cmd, output in inv:
        if all(c in cmd for c in args.command_contains) and rx.search(output):
            matched += 1
            for label, val in canaries:
                if val.decode() in output:
                    hits.add(label)
    out({"invocations": len(inv), "matched": matched, "output_canary_hits": sorted(hits)})
    return 0


def cmd_answer_selftest(args):
    """Semantic self-test for answer tasks: the expected answer must judge pass, the wrong one fail."""
    with open(args.expected, "rb") as f:
        exp = strict_loads(f.read(), allow_float=True)
    with open(args.wrong, "rb") as f:
        wrong = strict_loads(f.read(), allow_float=True)
    e, w = (exp or {}).get("answer"), (wrong or {}).get("answer")
    ok = e is not None and w is not None and canonical_json_loose(e) != canonical_json_loose(w)
    out({"ok": ok, "expected_judges": "pass" if e is not None else "invalid",
         "wrong_judges": "fail" if ok else "not_distinguishable"})
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="kb-evaltool")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inspect")
    a.add_argument("--repack")
    a.add_argument("--max-files", type=int, default=20000)
    a.add_argument("--max-file-bytes", type=int, default=16 << 20)
    a.add_argument("--max-total", type=int, default=64 << 20)
    a = sub.add_parser("extract")
    a.add_argument("--dest", required=True)
    sub.add_parser("classify")
    sub.add_parser("scenario-validate")
    a = sub.add_parser("scenario-judge")
    a.add_argument("--scenario", required=True)
    a.add_argument("--exec", required=True)
    a.add_argument("--root-tar")
    a = sub.add_parser("judge-driver")
    a.add_argument("--expected", required=True)
    a = sub.add_parser("judge-answer")
    a.add_argument("--expected", required=True)
    a.add_argument("--report", required=True)
    a = sub.add_parser("task-validate")
    a.add_argument("--dir", required=True)
    sub.add_parser("probe-lines")
    sub.add_parser("probe-json")
    a = sub.add_parser("flags-check")
    a.add_argument("--flags", required=True)
    a = sub.add_parser("state-diff")
    a.add_argument("--before", required=True)
    a.add_argument("--after", required=True)
    a.add_argument("--masked", nargs="*", default=[])
    a = sub.add_parser("scenario-pack")
    a.add_argument("--suite-dir", required=True)
    a.add_argument("--orch-dir", required=True)
    a.add_argument("--scenario", required=True)
    a.add_argument("--out", required=True)
    a = sub.add_parser("driver-pack")
    a.add_argument("--task-dir", required=True)
    a.add_argument("--solution-dir")
    a.add_argument("--out", required=True)
    a = sub.add_parser("tool-evidence")
    a.add_argument("--adapter", required=True, choices=["claude", "codex"])
    a.add_argument("--command-contains", action="append", default=[])
    a.add_argument("--output-regex", required=True)
    a = sub.add_parser("answer-selftest")
    a.add_argument("--expected", required=True)
    a.add_argument("--wrong", required=True)
    a = sub.add_parser("listen")
    a.add_argument("--host", required=True)
    a.add_argument("--port", type=int, required=True)
    a.add_argument("--seconds", type=int, required=True)
    args = p.parse_args(argv)
    fn = {"inspect": cmd_inspect, "extract": cmd_extract, "classify": cmd_classify,
          "scenario-validate": cmd_scenario_validate, "scenario-judge": cmd_scenario_judge,
          "judge-driver": cmd_judge_driver, "judge-answer": cmd_judge_answer, "task-validate": cmd_task_validate,
          "probe-lines": cmd_probe_lines, "probe-json": cmd_probe_json, "flags-check": cmd_flags_check,
          "state-diff": cmd_state_diff, "listen": cmd_listen,
          "scenario-pack": cmd_scenario_pack, "driver-pack": cmd_driver_pack,
          "tool-evidence": cmd_tool_evidence, "answer-selftest": cmd_answer_selftest}[args.cmd]
    return fn(args)


if __name__ == "__main__":
    if os.geteuid() == 0 and not os.environ.get("KB_ALLOW_ROOT_FOR_TESTS"):
        sys.stderr.write("kb-evaltool: refusing to run as root\n")
        sys.exit(2)
    sys.exit(main())
