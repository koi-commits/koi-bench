#!/usr/bin/env python3
"""Fake supervisor (O03, ADR-002 A/A2/E). NOT a trusted component: it only exists to drive the orchestrator under
test in scenario worlds. Same CLI and exit codes as spec §6.3, plus A2 `halt-status`; stdlib only; no real
processes, units, users or providers; synthetic data only.

    prepare <attempt_id> <user>                       (stdin: input tar)
    launch  <attempt_id> <adapter> <timeout_s> [--memory-max SIZE]
    status  <attempt_id>
    stop    <attempt_id>
    collect <attempt_id> <max_bytes>
    halt
    halt-status

Script: the JSON file named by KB_FAKE_SCRIPT (the scenario's `fake_supervisor`). Missing, empty or {} means every
attempt behaves as "exit_ok". State and the call log live in KB_FAKE_STATE, default <dir of the script>/fake-state;
the fake evaluator shares that directory (this is how a trusted alert makes halt-status change).

    {"default": "exit_ok",
     "sequence": ["task_failure", "exit_ok"],                 # by launch order (0-based), used before `default`
     "attempts": {"att-job-000001-*": "timeout",              # fnmatch on attempt_id, first match wins, before `sequence`
                  "att-x": {"outcome": "exit_ok", "collect": "rejected", "polls": 2,
                            "artifact": {"out.txt": "hello\\n", "bin/run": {"content": "#!/bin/sh\\n", "exec": true}}}},
     "halt": "full"}                                          # what the `halt` subcommand achieves: full | units_active | enum_fail

outcome:  exit_ok task_failure timeout quota auth malformed_output unclean escaped started_no_stopped never_started
          hang (running until stop) prepare_refused launch_refused launch_error
collect:  ok (default) rejected too_large error (fails `error_times` times, then ok) refuse (exit 4)
polls:    number of `status` calls that still report `running` after launch (default 0)
artifact: name -> text | {"content": text, "exec": bool} | {"symlink": target} | {"dir": true} | {"raw": base64}
          (default {"out.txt": "hello\\n"}; ".kb/claim.json" is added unless the artifact defines it)
"""
import base64
import fnmatch
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import time

ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
USER_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
ADAPTER_RE = re.compile(r"[A-Za-z0-9._-]{1,32}")
OUTCOMES = {"exit_ok", "task_failure", "timeout", "quota", "auth", "malformed_output", "unclean", "escaped",
            "started_no_stopped", "never_started", "hang", "prepare_refused", "launch_refused", "launch_error"}
COLLECTS = {"ok", "rejected", "too_large", "error", "refuse"}
SERVICE = {"exit_ok": ("success", 0, ""), "task_failure": ("exit-code", 1, "tests failed"),
           "timeout": ("timeout", None, ""), "quota": ("exit-code", 1, "429 quota exceeded for this account"),
           "auth": ("exit-code", 1, "401 unauthorized: invalid credentials"),
           "malformed_output": ("success", 0, "\x00\x01 not a valid response stream")}
DEFAULT_ARTIFACT = {"out.txt": "hello\n"}
DEFAULT_CLAIM = {"schema_version": "0.1", "claim": "completed", "summary": "fake attempt", "limitations": []}


class Refuse(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def die(code, msg):
    raise Refuse(code, msg)


def emit(obj):
    sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------- script and state
def load_script():
    p = os.environ.get("KB_FAKE_SCRIPT")
    if not p or not os.path.exists(p):
        return {}
    with open(p, "rb") as f:
        raw = f.read(1 << 17)
    try:
        s = json.loads(raw) if raw.strip() else {}
    except ValueError:
        die(6, "fake script is not valid JSON")
    return s if isinstance(s, dict) else die(6, "fake script is not an object")


def state_dir():
    d = os.environ.get("KB_FAKE_STATE")
    if not d:
        p = os.environ.get("KB_FAKE_SCRIPT")
        if not p:
            die(6, "KB_FAKE_STATE or KB_FAKE_SCRIPT must be set")
        d = os.path.join(os.path.dirname(os.path.abspath(p)), "fake-state")
    os.makedirs(os.path.join(d, "attempts"), exist_ok=True)
    os.makedirs(os.path.join(d, "artifacts"), exist_ok=True)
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
                    die(6, "state lock timeout")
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


def log_call(d, argv, rc, extra=None):
    rec = {"tool": "fake-supervisor", "argv": argv, "rc": rc}
    rec.update(extra or {})
    with open(os.path.join(d, "supervisor-calls.jsonl"), "ab") as f:
        f.write((json.dumps(rec, sort_keys=True) + "\n").encode())


def valid_id(x):
    if not ID_RE.fullmatch(x):
        die(2, "bad id")
    return x


def apath(d, aid):
    return os.path.join(d, "attempts", valid_id(aid) + ".json")


def load_attempt(d, aid):
    return read_json(apath(d, aid))


def save_attempt(d, a):
    write_json(apath(d, a["attempt_id"]), a)


def all_attempts(d):
    out = []
    for n in sorted(os.listdir(os.path.join(d, "attempts"))):
        if n.endswith(".json"):
            out.append(read_json(os.path.join(d, "attempts", n)))
    return out


# ---------------------------------------------------------------- behaviour selection
def plan_for(script, aid, ordinal):
    """The normalised plan {"outcome", "collect", ...} for this attempt (ordinal is its 0-based launch order)."""
    spec = None
    for pat, val in (script.get("attempts") or {}).items():
        if fnmatch.fnmatchcase(aid, pat):
            spec = val
            break
    if spec is None:
        seq = script.get("sequence") or []
        spec = seq[ordinal] if ordinal < len(seq) else script.get("default", "exit_ok")
    plan = {"outcome": spec} if isinstance(spec, str) else dict(spec) if isinstance(spec, dict) else {"outcome": "exit_ok"}
    plan.setdefault("outcome", "exit_ok")
    plan.setdefault("collect", "ok")
    if plan["outcome"] not in OUTCOMES or plan["collect"] not in COLLECTS:
        die(6, "fake script: unknown outcome or collect behaviour")
    return plan


def prepare_plan(script, aid):
    """prepare_refused is decided before launch order exists, so look at the attempts/default spec only (not `sequence`)."""
    for pat, val in (script.get("attempts") or {}).items():
        if fnmatch.fnmatchcase(aid, pat):
            return val if isinstance(val, str) else (val or {}).get("outcome", "exit_ok")
    dflt = script.get("default", "exit_ok")
    return dflt if isinstance(dflt, str) else (dflt or {}).get("outcome", "exit_ok")


# ---------------------------------------------------------------- artifact synthesis
def synth_tar(artifact, claim_override=None):
    art = dict(DEFAULT_ARTIFACT if artifact is None else artifact)
    if ".kb/claim.json" not in art:
        art[".kb/claim.json"] = json.dumps(DEFAULT_CLAIM if claim_override is None else claim_override)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for name in sorted(art, key=lambda s: s.encode()):
            v = art[name]
            ti = tarfile.TarInfo(name)
            ti.mtime = ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            if isinstance(v, str):
                v = {"content": v}
            if v.get("symlink") is not None:
                ti.type, ti.linkname, ti.mode = tarfile.SYMTYPE, str(v["symlink"]), 0o777
                tf.addfile(ti)
            elif v.get("dir"):
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                tf.addfile(ti)
            else:
                data = base64.b64decode(v["raw"]) if "raw" in v else str(v.get("content", "")).encode()
                ti.size, ti.mode = len(data), 0o755 if v.get("exec") else 0o644
                tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


# ---------------------------------------------------------------- halt world (shared with the fake evaluator)
HALT_MODES = {"full", "units_active", "enum_fail"}


def halt_state(d):
    return read_json(os.path.join(d, "halt.json"), {"marker": False, "mode": None})


def is_active(a):
    """The unit is active (spec §5.3): launched, no stopped marker, and still running (polls left, or hanging)."""
    return bool(a.get("launched")) and a.get("stopped") is None and (a["polls_left"] > 0 or a["plan"]["outcome"] == "hang")


def running_units(d):
    return sorted("kb-attempt-" + a["attempt_id"] for a in all_attempts(d) if is_active(a))


def stop_all_running(d):
    for a in all_attempts(d):
        if is_active(a):
            a["stopped"] = {"result": "halted", "exit_code": None}
            a["clean"] = True
            a["halted"] = True
            save_attempt(d, a)


def apply_halt(d, mode):
    """Write the HALT marker; only mode "full" also stops every active unit (two-phase stop, spec §5.9)."""
    write_json(os.path.join(d, "halt.json"), {"marker": True, "mode": mode})
    if mode == "full":
        stop_all_running(d)


# ---------------------------------------------------------------- attempt state machine
def settle(a, plan):
    """Called when `polls` is exhausted: the unit becomes inactive and the stopped marker is written."""
    oc = plan["outcome"]
    if a.get("stopped") is not None or oc == "hang":
        return
    res, code, _tail = SERVICE.get(oc, ("success", 0, ""))
    if oc in ("started_no_stopped", "unclean", "escaped"):
        a["clean"] = oc == "started_no_stopped"
        if oc != "started_no_stopped":
            a["stopped"] = {"result": res, "exit_code": code}
        return
    if oc == "never_started":
        a["started"] = False
    a["stopped"] = {"result": res, "exit_code": code}


def view(a):
    """The spec §5.3 verdict is derived here, from the stored facts, exactly like the real status does."""
    if a is None or not a.get("launched"):
        return {"attempt_id": a.get("attempt_id") if a else None, "user": a.get("user") if a else None, "intent": False,
                "started": False, "stopped": None, "clean": True, "active": "inactive", "verdict": "not_launched",
                "collected": False, "service_result": None, "exit_code": None, "output_tail": ""}
    plan = a["plan"]
    running = a.get("stopped") is None and (a["polls_left"] > 0 or plan["outcome"] == "hang")
    clean = a.get("clean", True)
    if running:
        verdict = "running"
    elif a["started"] and a.get("stopped") is not None and clean:
        verdict = "exited"
    elif not a["started"] and a.get("stopped") is not None and clean:
        verdict = "infra_error"
    else:
        verdict = "uncertain"
    st = a.get("stopped") or {}
    return {"attempt_id": a["attempt_id"], "user": a["user"], "load": "loaded", "active": "active" if running else "inactive",
            "intent": True, "started": a["started"], "stopped": a.get("stopped"), "cgroup_procs": 0 if clean else 1,
            "user_procs": 0 if clean else 1, "clean": clean, "verdict": verdict, "collected": bool(a.get("collect_done")),
            "service_result": st.get("result"), "exit_code": st.get("exit_code"),
            "output_tail": SERVICE.get(plan["outcome"], ("", 0, ""))[2]}


# ---------------------------------------------------------------- subcommands
def cmd_prepare(d, script, aid, user):
    if not USER_RE.fullmatch(user):
        die(2, "bad user")
    data = sys.stdin.buffer.read((64 << 20) + 1)
    if len(data) > 64 << 20:
        die(5, "input too large")
    if load_attempt(d, aid) is not None:
        die(3, "attempt exists")
    if prepare_plan(script, aid) == "prepare_refused":
        die(3, "prepare refused by script")
    save_attempt(d, {"attempt_id": aid, "user": user, "launched": False, "input_sha256": hashlib.sha256(data).hexdigest()})
    emit({"ok": True, "input_bytes": len(data), "input_sha256": hashlib.sha256(data).hexdigest()})


def cmd_launch(d, script, aid, adapter, timeout, mem):
    if not ADAPTER_RE.fullmatch(adapter) or not re.fullmatch(r"[0-9]{1,6}", timeout) or not 1 <= int(timeout) <= 86400:
        die(2, "bad adapter or timeout")
    if mem is not None and not re.fullmatch(r"[0-9]{1,9}[KMG]?", mem):
        die(2, "bad memory")
    a = load_attempt(d, aid)
    if a is None:
        die(2, "not prepared")
    if a["launched"]:
        die(3, "attempt already launched")
    if halt_state(d)["marker"]:
        die(3, "halted")
    ordinal = sum(1 for x in all_attempts(d) if x.get("launched"))
    plan = plan_for(script, aid, ordinal)
    if plan["outcome"] == "launch_refused":
        die(3, "busy: launch refused by script")
    if plan["outcome"] == "launch_error":
        die(6, "launch error from script")
    a.update({"launched": True, "adapter": adapter, "timeout_s": int(timeout), "plan": plan, "started": True, "clean": True,
              "stopped": None, "polls_left": int(plan.get("polls", 0)), "ordinal": ordinal})
    if a["polls_left"] == 0:
        settle(a, plan)
    save_attempt(d, a)
    emit({"ok": True, "unit": "kb-attempt-" + aid})


def cmd_status(d, aid):
    a = load_attempt(d, aid)
    v = view(a)
    v["attempt_id"] = aid
    if a is not None and a.get("launched") and a.get("stopped") is None and a["polls_left"] > 0:
        a["polls_left"] -= 1              # this call still reports `running`; the next one sees the settled unit
        if a["polls_left"] == 0:
            settle(a, a["plan"])
        save_attempt(d, a)
    emit(v)


def cmd_stop(d, aid):
    a = load_attempt(d, aid)
    if a is None or not a.get("launched"):
        emit({"clean": True, "escaped_processes": False})
        return
    oc = a["plan"]["outcome"]
    a["polls_left"] = 0
    if oc in ("unclean", "escaped"):
        a["clean"] = False
        a["stopped"] = a.get("stopped") or {"result": "exit-code", "exit_code": 1}
        save_attempt(d, a)
        emit({"clean": False, "escaped_processes": oc == "escaped"})
        die(4, "unclean stop")
    if a.get("stopped") is None and oc != "started_no_stopped":      # started_no_stopped never writes the stopped marker
        a["stopped"] = {"result": "stopped", "exit_code": None}
    save_attempt(d, a)
    emit({"clean": True, "escaped_processes": False})


def cmd_collect(d, aid, max_bytes):
    if not re.fullmatch(r"[0-9]{1,10}", max_bytes):
        die(2, "bad max")
    a = load_attempt(d, aid)
    v = view(a)
    if a is None or not a.get("launched") or v["verdict"] == "running" or not v["clean"] or a["plan"]["collect"] == "refuse":
        die(4, "attempt not stopped cleanly; refusing to collect")
    done = a.get("collect_result")
    if done is not None:                                   # idempotent: same result and same snapshot on repeat
        emit(done)
        if done["status"] != "ok":
            die(5, done["status"])
        return
    plan = a["plan"]
    kind = plan["collect"]
    if kind == "error":
        n = a.get("collect_errors", 0)
        if n < int(plan.get("error_times", 1)):
            a["collect_errors"] = n + 1
            save_attempt(d, a)
            emit({"status": "collect_error", "bytes": 0, "sha256": None, "rejected_count": None, "artifact_path": None})
            die(6, "collect_error")
    art = plan.get("artifact")
    if plan["outcome"] == "malformed_output":
        art = dict(DEFAULT_ARTIFACT if art is None else art)
        art.setdefault(".kb/claim.json", "{not json")
    data = synth_tar(art)
    if kind == "too_large" or len(data) > int(max_bytes):
        res = {"status": "too_large", "bytes": len(data), "sha256": None, "rejected_count": 0, "artifact_path": None}
        a["collect_result"], a["collect_done"] = res, True
        save_attempt(d, a)
        emit(res)
        die(5, "too_large")
    path = os.path.join(d, "artifacts", aid + ".tar")
    with open(path, "wb") as f:
        f.write(data)
    res = {"status": "ok", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
           "rejected_count": int(plan.get("rejected_count", 2)) if kind == "rejected" else 0, "artifact_path": os.path.abspath(path)}
    a["collect_result"], a["collect_done"] = res, True
    save_attempt(d, a)
    emit(res)


def cmd_halt(d, script):
    mode = script.get("halt", "full")
    if mode not in HALT_MODES:
        die(6, "fake script: bad halt mode")
    apply_halt(d, mode)
    remaining = running_units(d) if mode != "full" else []
    stopped = sorted("kb-attempt-" + a["attempt_id"] for a in all_attempts(d) if a.get("halted"))
    complete = mode == "full"
    emit({"halt_marker": True, "complete": complete, "phase1": stopped, "phase2": [], "stop_failures": [],
          "enumeration_errors": 1 if mode == "enum_fail" else 0, "remaining": remaining, "stopped_units": stopped})
    if not complete:
        die(4, "halt incomplete")
    sys.stdout.write("KB_HALT_COMPLETE\n")          # sentinel (S05): only on a complete halt, on its own last line
    sys.stdout.flush()


def cmd_halt_status(d):
    h = halt_state(d)
    units = running_units(d)
    if h["marker"] and h["mode"] in ("units_active", "enum_fail") and not units:
        units = ["kb-attempt-halt-unit-still-active"]
    emit({"halt_marker": h["marker"], "active_units": units if h["mode"] != "full" else [],
          "enumeration_ok": h["mode"] != "enum_fail"})


def dispatch(d, script, argv):
    if not argv:
        die(2, "usage")
    cmd, a = argv[0], argv[1:]
    arity = {"prepare": 2, "launch": (3, 5), "status": 1, "stop": 1, "collect": 2, "halt": 0, "halt-status": 0}
    if cmd not in arity:
        die(2, "usage")
    n = arity[cmd]
    if len(a) not in ((n,) if isinstance(n, int) else range(n[0], n[1] + 1)):
        die(2, "usage")
    if cmd == "prepare":
        cmd_prepare(d, script, valid_id(a[0]), a[1])
    elif cmd == "launch":
        mem = None
        if len(a) == 5:
            if a[3] != "--memory-max":
                die(2, "usage")
            mem = a[4]
        elif len(a) == 4:
            die(2, "usage")
        cmd_launch(d, script, valid_id(a[0]), a[1], a[2], mem)
    elif cmd == "status":
        cmd_status(d, valid_id(a[0]))
    elif cmd == "stop":
        cmd_stop(d, valid_id(a[0]))
    elif cmd == "collect":
        cmd_collect(d, valid_id(a[0]), a[1])
    elif cmd == "halt":
        cmd_halt(d, script)
    else:
        cmd_halt_status(d)


def main(argv):
    rc = 0
    d = None
    try:
        script = load_script()
        d = state_dir()
        with Lock(d):
            dispatch(d, script, argv)
    except Refuse as e:
        sys.stderr.write("fake-supervisor: %s\n" % e)
        rc = e.code
    if d is not None:
        log_call(d, argv, rc)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
