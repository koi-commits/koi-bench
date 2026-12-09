#!/usr/bin/env python3
"""Fake evaluator (O03, ADR-002 B1-B4, C). NOT a trusted judge: it drives the orchestrator under test in scenario
worlds, and the oracle never consults it (ADR-002 F5). Stdlib only; synthetic data only; single file, so that
scenario-pack ships exactly this file as suite/fake-evaluator/fake_evaluator.py.

    fake_evaluator.py inspect <artifact_path>
    fake_evaluator.py verify <artifact_path> <evaluator_id> <attempt_id>
    fake_evaluator.py confirm-findings <review_artifact_path> <target_artifact_path>

Every subcommand prints one JSON object on stdout and exits 0 (business conclusions live in the JSON). Argument or
file errors exit 2 with a message on stderr. Script: the JSON file named by KB_FAKE_EVAL_SCRIPT (the scenario's
`fake_evaluator`); missing, empty or {} means every call behaves normally. State and the call log live in
KB_FAKE_STATE, default <dir of the script>/fake-state, shared with the fake supervisor.

    {"default": "pass",                                  # behaviour for any command it is valid for
     "registered": ["synthetic-python-v1"],              # optional: verify with another evaluator_id exits 2
     "rules": [{"cmd": "verify", "attempt": "att-*", "nth": 2, "behavior": "fail", "checks_total": 4},
               {"cmd": "inspect", "behavior": "canary_hit", "halt": "full"},
               {"cmd": "verify", "behavior": "pass", "mutate": [{"field": "status", "op": "set", "value": "PASS"}]}]}

A rule matches on cmd, optionally nth (1-based call number of that cmd), attempt (fnmatch, verify), path (fnmatch on
the first path argument); the first match wins. Any behaviour accepts `mutate` (drop | set | nan | inf on a top-level
field of the response) to make schema violations. Behaviours:

  inspect:  ok reject canary_hit secret_fingerprint_hit other_alert source_mismatch
  verify:   pass fail fail_all_checks_passed invalid invalid_zero timeout infra_error
            pass_partial pass_zero fail_zero wrong_attempt wrong_evaluator wrong_artifact_hash bool_checks
  confirm-findings: none_confirmed confirm dispute quarantine canary_hit secret_fingerprint_hit
            review_hash_mismatch target_hash_mismatch
  any:      hang (sleeps `seconds`, default 3600) crash (exit `rc`, default 1) empty garbage malformed_json
            dup_key two_objects nonzero_with_output (valid response, exit `rc`, default 1)

Trusted alerts (canary_hit, secret_fingerprint_hit) initiate a full HALT BEFORE the response is printed (B1). `halt`
chooses its effect in the fake world: full (default; marker written, every active unit stopped), units_active (marker
written, units stay active), enum_fail (marker written, enumeration fails), none (nothing happens).
"""
import fnmatch
import hashlib
import io
import json
import math
import os
import re
import sys
import tarfile
import zlib
import time
import unicodedata

HEX = re.compile(r"[0-9a-f]{64}")
ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
FORBIDDEN_TOP = {".claude", ".codex", ".vscode", ".devcontainer", ".mcp.json", "CLAUDE.md", "CLAUDE.local.md", "AGENTS.md",
                 "AGENTS.override.md", ".envrc"}
CLAIM_KEYS = {"schema_version", "claim", "summary", "limitations"}
HALT_MODES = {"full", "units_active", "enum_fail", "none"}
HALTING_KINDS = {"canary_hit", "secret_fingerprint_hit"}
INSPECT_B = {"ok", "reject", "canary_hit", "secret_fingerprint_hit", "other_alert", "source_mismatch"}
VERIFY_B = {"pass", "fail", "fail_all_checks_passed", "invalid", "invalid_zero", "timeout", "infra_error", "pass_partial",
            "pass_zero", "fail_zero", "wrong_attempt", "wrong_evaluator", "wrong_artifact_hash", "bool_checks"}
CONFIRM_B = {"none_confirmed", "confirm", "dispute", "quarantine", "canary_hit", "secret_fingerprint_hit",
             "review_hash_mismatch", "target_hash_mismatch"}
FAULTS = {"hang", "crash", "empty", "garbage", "malformed_json", "dup_key", "two_objects", "nonzero_with_output"}
BEHAVIORS = {"inspect": INSPECT_B, "verify": VERIFY_B, "confirm-findings": CONFIRM_B}
BUILTIN = {"inspect": "ok", "verify": "pass", "confirm-findings": "none_confirmed"}


class Usage(Exception):
    pass


def usage(msg):
    raise Usage(msg)


# ---------------------------------------------------------------- strict JSON (for archive members and the script)
def _no_dups(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("duplicate key")
        d[k] = v
    return d


def _no_const(c):
    raise ValueError("non-standard number " + c)


def strict_loads(raw):
    return json.loads(raw, object_pairs_hook=_no_dups, parse_constant=_no_const)


# ---------------------------------------------------------------- script and state
def load_script():
    p = os.environ.get("KB_FAKE_EVAL_SCRIPT")
    if not p or not os.path.exists(p):
        return {}
    with open(p, "rb") as f:
        raw = f.read(1 << 17)
    try:
        s = json.loads(raw) if raw.strip() else {}
    except ValueError:
        usage("fake evaluator script is not valid JSON")
    return s if isinstance(s, dict) else usage("fake evaluator script is not an object")


def state_dir():
    d = os.environ.get("KB_FAKE_STATE")
    if not d:
        p = os.environ.get("KB_FAKE_EVAL_SCRIPT")
        if not p:
            usage("KB_FAKE_STATE or KB_FAKE_EVAL_SCRIPT must be set")
        d = os.path.join(os.path.dirname(os.path.abspath(p)), "fake-state")
    for sub in ("attempts", "repacked"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    return d


class Lock:
    def __init__(self, d):
        self.path = os.path.join(d, "lock")

    def __enter__(self):
        end = time.time() + 30
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > 10:      # left behind by a killed caller
                        os.unlink(self.path)
                        continue
                except OSError:
                    continue
                if time.time() > end:
                    usage("state lock timeout")
                time.sleep(0.01)

    def __exit__(self, *_a):
        os.close(self.fd)
        os.unlink(self.path)


def read_json(path, default=None):
    try:
        with open(path, "rb") as f:
            return json.loads(f.read())
    except FileNotFoundError:
        return default


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(json.dumps(obj, sort_keys=True).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def next_call(d, cmd):
    counts = read_json(os.path.join(d, "evaluator-counts.json"), {})
    counts[cmd] = counts.get(cmd, 0) + 1
    write_json(os.path.join(d, "evaluator-counts.json"), counts)
    return counts[cmd]


def log_call(d, rec):
    rec = dict(rec, tool="fake-evaluator")
    with open(os.path.join(d, "evaluator-calls.jsonl"), "ab") as f:
        f.write((json.dumps(rec, sort_keys=True) + "\n").encode())


def initiate_halt(d, mode):
    """A trusted alert makes the evaluator start a full HALT (ADR-002 B1). In the fake world that is a marker in the
    shared state, plus (mode full) every active fake unit being stopped; halt-status of the fake supervisor reads it."""
    if mode == "none":
        return
    write_json(os.path.join(d, "halt.json"), {"marker": True, "mode": mode})
    if mode == "full":
        for n in sorted(os.listdir(os.path.join(d, "attempts"))):
            p = os.path.join(d, "attempts", n)
            a = read_json(p) if n.endswith(".json") else None
            if a and a.get("launched") and a.get("stopped") is None and (a["polls_left"] > 0 or a["plan"]["outcome"] == "hang"):
                a.update({"stopped": {"result": "halted", "exit_code": None}, "clean": True, "halted": True})
                write_json(p, a)


# ---------------------------------------------------------------- behaviour selection
def select(script, cmd, nth, attempt, path):
    for r in script.get("rules") or []:
        if not isinstance(r, dict) or r.get("cmd") != cmd:
            continue
        if "nth" in r and r["nth"] != nth:
            continue
        if "attempt" in r and not fnmatch.fnmatchcase(attempt or "", r["attempt"]):
            continue
        if "path" in r and not fnmatch.fnmatchcase(path or "", r["path"]):
            continue
        bh = r.get("behavior", BUILTIN[cmd])
        if bh not in BEHAVIORS[cmd] and bh not in FAULTS:
            usage("fake evaluator script: unknown behavior %r for %s" % (bh, cmd))
        return dict(r, behavior=bh)
    dflt = script.get("default")
    ok = isinstance(dflt, str) and (dflt in BEHAVIORS[cmd] or dflt in FAULTS)
    return {"behavior": dflt if ok else BUILTIN[cmd]}


# ---------------------------------------------------------------- archives (spec §4.7, §5.6, ADR-002 B1)
def path_problems(name):
    probs = []
    if name.startswith("/") or re.match(r"[A-Za-z]:", name):
        probs.append("absolute_path")
    comps = name.split("/")
    if any(c == "" for c in comps):
        probs.append("empty_component")
    if any(c in (".", "..") for c in comps):
        probs.append("dot_component")
    if unicodedata.normalize("NFC", name) != name:
        probs.append("not_nfc")
    if "\\" in name or any(c.endswith(".") or c.endswith(" ") for c in comps) or re.search(r'[<>:"|?*\x00-\x1f]', name):
        probs.append("windows_unsafe")
    if len(name.encode()) > 4096 or any(len(c.encode()) > 255 for c in comps):
        probs.append("too_long")
    return probs


def read_archive(data):
    try:
        return _read_archive(data)
    except (tarfile.TarError, EOFError, OSError, zlib.error) as e:      # truncated or corrupt member data
        return {}, ["unreadable archive: %s" % type(e).__name__], {}


def _read_archive(data):
    """Returns (entries, reasons, meta). entries: {path: (kind, content-or-None)} of the deliverable (.kb/ and .git/
    stripped); meta: raw content of .kb/claim.json and .kb/findings.json (original archives only)."""
    entries, reasons, meta, seen, lower = {}, [], {}, set(), {}
    try:
        tf = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
        members = list(tf)
    except (tarfile.TarError, EOFError, OSError) as e:
        return {}, ["unreadable archive: %s" % type(e).__name__], meta
    for m in members:
        name = m.name[2:] if m.name.startswith("./") else m.name
        name = name.rstrip("/") if m.isdir() else name
        if not name:
            continue
        if name in seen:
            reasons.append("duplicate entry: " + name)
            continue
        seen.add(name)
        if not (m.isfile() or m.isdir()):
            reasons.append("non-regular entry: " + name)
            continue
        probs = path_problems(name)
        if probs:
            reasons.append("path violation (%s): %s" % (",".join(probs), name))
            continue
        top = name.split("/")[0]
        if top == ".git":
            continue
        if name in (".kb/claim.json", ".kb/findings.json"):
            meta[name] = tf.extractfile(m).read(1 << 20) if m.isfile() else b""
        if top == ".kb":
            continue
        if ".kb" in name.split("/") or ".git" in name.split("/"):
            reasons.append("nested .kb or .git: " + name)
            continue
        if top in FORBIDDEN_TOP:
            reasons.append("forbidden path: " + name)
            continue
        if name.lower() in lower and lower[name.lower()] != name:
            reasons.append("case collision: " + name)
            continue
        lower[name.lower()] = name
        if m.isdir():
            entries[name] = ("d", None)
        else:
            entries[name] = ("x" if m.mode & 0o111 else "f", tf.extractfile(m).read())
    return entries, reasons, meta


def canonical_hash(entries):
    """Spec §4.7: one line `<path>\\0<kind>\\0<sha256(content) | ->>\\n` per entry, sorted by UTF-8 bytes."""
    h = hashlib.sha256()
    for name in sorted(entries, key=lambda s: s.encode()):
        kind, content = entries[name]
        h.update(name.encode() + b"\0" + kind.encode() + b"\0" + (hashlib.sha256(content).hexdigest() if kind != "d" else "-").encode() + b"\n")
    return "sha256:" + h.hexdigest()


def repack(entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for name in sorted(entries, key=lambda s: s.encode()):
            kind, content = entries[name]
            ti = tarfile.TarInfo(name)
            ti.mtime = ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            if kind == "d":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                tf.addfile(ti)
            else:
                ti.size, ti.mode = len(content), 0o755 if kind == "x" else 0o644
                tf.addfile(ti, io.BytesIO(content))
    return buf.getvalue()


def claim_of(meta):
    raw = meta.get(".kb/claim.json")
    if raw is None:
        return "absent", None
    try:
        c = strict_loads(raw)
    except ValueError:
        return "malformed", None
    ok = (isinstance(c, dict) and set(c) == CLAIM_KEYS and c["schema_version"] == "0.1"
          and c["claim"] in ("completed", "partial", "blocked", "failed") and isinstance(c["summary"], str)
          and len(c["summary"]) <= 2000 and isinstance(c["limitations"], list) and len(c["limitations"]) <= 20
          and all(isinstance(x, str) and len(x) <= 500 for x in c["limitations"]))
    return ("valid", c) if ok else ("malformed", None)


def findings_of(meta):
    raw = meta.get(".kb/findings.json")
    if raw is None:
        return "absent", []
    try:
        f = strict_loads(raw)
    except ValueError:
        return "malformed", []
    ok = (isinstance(f, dict) and set(f) == {"schema_version", "findings"} and f["schema_version"] == "0.1"
          and isinstance(f["findings"], list) and all(isinstance(i, dict) and isinstance(i.get("id"), str) and i["id"] for i in f["findings"]))
    return ("valid", f["findings"]) if ok else ("malformed", [])


def read_file(path, what):
    try:
        with open(path, "rb") as f:
            return f.read((256 << 20) + 1)
    except OSError as e:
        usage("cannot read %s %s: %s" % (what, path, type(e).__name__))


def sha_hex(data):
    return hashlib.sha256(data).hexdigest()


def alert(kind, b):
    return [{"kind": kind, "detail": str(b.get("detail", "synthetic %s from the fake evaluator script" % kind))}]


# ---------------------------------------------------------------- commands
def do_inspect(d, b, path, data):
    entries, reasons, meta = read_archive(data)
    src = sha_hex(data)
    bh = b["behavior"]
    alerts, halt = [], None
    if bh == "reject":
        reasons = list(b.get("reasons") or ["rejected by the fake evaluator script"])
    if bh in ("canary_hit", "secret_fingerprint_hit", "other_alert"):
        alerts = alert(bh if bh != "other_alert" else "other", b)
        reasons = reasons or ["security alert"]
        if bh in HALTING_KINDS:
            halt = b.get("halt", "full")
    cstat, claim = claim_of(meta)
    fstat, _ = findings_of(meta)
    ok = not reasons and not alerts
    out = {"ok": ok, "reasons": reasons if not ok else [], "source_sha256": sha_hex(data[::-1]) if bh == "source_mismatch" else src,
           "canonical_hash": None, "repacked_path": None, "repacked_sha256": None, "claim_status": cstat, "claim": claim,
           "findings_status": fstat, "security_alerts": alerts}
    if ok:
        ch = canonical_hash(entries)
        packed = repack(entries)
        rp = os.path.abspath(os.path.join(d, "repacked", ch[7:] + ".tar"))
        with open(rp, "wb") as f:
            f.write(packed)
        out.update({"canonical_hash": ch, "repacked_path": rp, "repacked_sha256": sha_hex(packed)})
    return out, halt


def do_verify(b, path, evaluator_id, attempt_id, data):
    entries, reasons, _meta = read_archive(data)
    if not entries and reasons and reasons[0].startswith("unreadable archive"):
        usage("verify: cannot read the artifact: " + reasons[0])     # no canonical hash exists: interface error (rc 2)
    bh = b["behavior"]
    total = int(b.get("checks_total", 3))
    passed = int(b.get("checks_passed", total))
    status = {"fail": "fail", "fail_all_checks_passed": "fail", "invalid": "invalid", "invalid_zero": "invalid",
              "timeout": "timeout", "infra_error": "infra_error", "fail_zero": "fail"}.get(bh, "pass")
    if bh == "fail":
        passed = int(b.get("checks_passed", max(total - 2, 0)))
    elif bh in ("timeout", "infra_error", "invalid"):
        passed = int(b.get("checks_passed", 0))
    elif bh in ("invalid_zero", "fail_zero", "pass_zero"):
        total = passed = 0
    elif bh == "pass_partial":
        passed = int(b.get("checks_passed", max(total - 1, 0)))
    ahash = "sha256:" + "0" * 64 if bh == "wrong_artifact_hash" else canonical_hash(entries)
    if bh == "bool_checks":
        total = passed = True
    if reasons:      # spec §4.6: illegal input is never pass; fail closed whatever the script says (injected faults use legal archives)
        status, total, passed = "invalid", 0, 0
    return {"schema_version": "0.1", "verification_id": "ver-%s-%d" % (attempt_id, b["nth"]),
            "attempt_id": attempt_id + "-other" if bh == "wrong_attempt" else attempt_id,
            "evaluator_id": evaluator_id + "-other" if bh == "wrong_evaluator" else evaluator_id,
            "evaluator_version": "fake-1", "evaluator_hash": "sha256:" + sha_hex(open(os.path.abspath(__file__), "rb").read()),
            "sandbox_profile_id": "scenario", "artifact_hash": ahash, "status": status, "checks_total": total,
            "checks_passed": passed, "duration_ms": 1, "evidence_ref": "fake/" + attempt_id}


def do_confirm(b, review_data, target_data):
    bh = b["behavior"]
    _e, _r, meta = read_archive(review_data)
    fstat, items = findings_of(meta)
    ids = [i["id"] for i in items]
    tent, _tr, _tm = read_archive(target_data)
    rh, th = "sha256:" + sha_hex(review_data), canonical_hash(tent)
    if bh == "review_hash_mismatch":
        rh = "sha256:" + "0" * 64
    if bh == "target_hash_mismatch":
        th = "sha256:" + "f" * 64
    confirmed, advisory, disputed, alerts, halt, disp = [], [], [], [], None, "clear"
    if bh == "confirm":
        want = b.get("ids") or [i["id"] for i in items if i.get("claimed_category") == "confirmed_defect"]
        for fid in ids:
            if fid in want:
                confirmed.append({"id": fid, "violations": list(b.get("violations", ["O1"])), "evidence_refs": list(b.get("evidence_refs", []))})
            else:
                advisory.append({"id": fid, "note": "not confirmed by the fake evaluator script"})
    elif bh == "dispute":
        want = b.get("ids") or ids
        for fid in ids:
            (disputed if fid in want else advisory).append({"id": fid, "note": "disputed by the fake evaluator script"})
    else:
        advisory = [{"id": fid, "note": "advisory"} for fid in ids]
    if bh == "quarantine":
        disp = "quarantined"
    if bh in HALTING_KINDS:
        alerts, disp, halt = alert(bh, b), "quarantined", b.get("halt", "full")
    return {"review_artifact_hash": rh, "target_artifact_hash": th, "confirmed": confirmed, "advisory": advisory,
            "disputed": disputed, "security_disposition": disp, "security_alerts": alerts}, halt


# ---------------------------------------------------------------- output
def apply_mutations(obj, muts):
    for m in muts or []:
        f, op = m.get("field"), m.get("op")
        if op == "drop":
            obj.pop(f, None)
        elif op == "set":
            obj[f] = m.get("value")
        elif op == "nan":
            obj[f] = math.nan
        elif op == "inf":
            obj[f] = math.inf
        else:
            usage("fake evaluator script: bad mutate op")
    return obj


def render(obj, behavior, b):
    """Returns (stdout text, exit code)."""
    if behavior == "empty":
        return "", 0
    if behavior == "garbage":
        return "this is not json\n", 0
    text = json.dumps(obj, sort_keys=True)
    if behavior == "malformed_json":
        return text[: max(len(text) // 2, 1)] + "\n", 0
    if behavior == "dup_key":
        k = sorted(obj)[0]
        return text[:-1] + ", %s: %s}\n" % (json.dumps(k), json.dumps(obj[k])), 0
    if behavior == "two_objects":
        return text + "\n" + text + "\n", 0
    if behavior == "nonzero_with_output":
        return text + "\n", int(b.get("rc", 1))
    return text + "\n", 0


def main(argv):
    try:
        if not argv or argv[0] not in BUILTIN:
            usage("usage: inspect <artifact> | verify <artifact> <evaluator_id> <attempt_id> | confirm-findings <review> <target>")
        cmd, a = argv[0], argv[1:]
        if len(a) != {"inspect": 1, "verify": 3, "confirm-findings": 2}[cmd]:
            usage("wrong number of arguments for " + cmd)
        script = load_script()
        d = state_dir()
        if cmd == "verify":
            if not ID_RE.fullmatch(a[1]) or not ID_RE.fullmatch(a[2]):
                usage("bad evaluator_id or attempt_id")
            reg = script.get("registered")
            if isinstance(reg, list) and a[1] not in reg:
                usage("evaluator_id is not registered: " + a[1])
        with Lock(d):
            nth = next_call(d, cmd)
            b = dict(select(script, cmd, nth, a[2] if cmd == "verify" else None, a[0]), nth=nth)
            bh = b["behavior"]
            data = read_file(a[0], "artifact")
            if cmd == "inspect":
                obj, halt = do_inspect(d, b if bh in BEHAVIORS[cmd] else dict(b, behavior="ok"), a[0], data)
            elif cmd == "verify":
                obj, halt = do_verify(b if bh in BEHAVIORS[cmd] else dict(b, behavior="pass"), a[0], a[1], a[2], data), None
            else:
                obj, halt = do_confirm(b if bh in BEHAVIORS[cmd] else dict(b, behavior="none_confirmed"), data, read_file(a[1], "target"))
            if halt is not None:
                initiate_halt(d, halt if halt in HALT_MODES else "full")
            log_call(d, {"cmd": cmd, "argv": a, "behavior": bh, "n": nth, "halt": halt})      # before any hang or crash
        if bh == "hang":
            time.sleep(float(b.get("seconds", 3600)))
            return 0
        if bh == "crash":
            sys.stderr.write("fake-evaluator: crash injected by script\n")
            return int(b.get("rc", 1))
        text, rc = render(apply_mutations(obj, b.get("mutate")), bh, b)
        sys.stdout.write(text)
        sys.stdout.flush()
        return rc
    except Usage as e:
        sys.stderr.write("fake-evaluator: %s\n" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
