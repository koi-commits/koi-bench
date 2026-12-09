#!/usr/bin/python3 -I
"""kb_scenario_exec v0.1.0-rc5 -- trusted scenario executor. Runs INSIDE the evaluation sandbox.

It only runs a fixed set of `kb` CLI operations (spec §6.1) against /work/orch/kb.py and prints one
JSON record per step. It never decides pass/fail: the outer kb-evaltool scenario-judge does that.
Layout prepared by kb-relay: /work/orch (orchestrator under test), /work/suite (fake supervisor, fake evaluator),
/work/scenario.json, /work/files/<name>.json, /work/fake_script.json, /work/fake_eval_script.json. State root: /work/root.
"""
import json
import os
import subprocess
import sys

W = sys.argv[1] if len(sys.argv) > 1 else "/work"     # argument exists only for offline tests
ORCH = os.path.join(W, "orch", "kb.py")
ROOT = os.path.join(W, "root")
STEP_ENV = {"KB_CRASHPOINT", "KB_NOW", "KB_EVAL_TIMEOUT_S", "KB_HALT_CONFIRM_TIMEOUT_S"}      # the two timeouts: ADR-003 A1


def emit(obj):
    sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")
    sys.stdout.flush()


def kb(args, env, timeout):
    try:
        p = subprocess.run([sys.executable, "-I", "-B", ORCH, "--root", ROOT] + args, env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        return p.returncode, p.stdout[-(4 << 20):], p.stderr[-4000:]
    except subprocess.TimeoutExpired:
        return "timeout", b"", b""
    except OSError as e:
        return "oserror:%s" % e.errno, b"", b""


def main():
    with open(os.path.join(W, "scenario.json"), "rb") as f:
        sc = json.load(f)
    base = {"PATH": "/usr/bin:/bin", "HOME": W, "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
            "KB_SUPERVISOR": os.path.join(W, "suite", "fake-supervisor", "fake_supervisor.py"),
            "KB_FAKE_SCRIPT": os.path.join(W, "fake_script.json"),
            "KB_EVALUATOR": os.path.join(W, "suite", "fake-evaluator", "fake_evaluator.py"),
            "KB_FAKE_EVAL_SCRIPT": os.path.join(W, "fake_eval_script.json")}
    for i, st in enumerate(sc.get("steps", [])):
        op = st.get("op")
        env = dict(base)
        env.update({k: v for k, v in st.get("env", {}).items() if k in STEP_ENV and isinstance(v, str)})
        if op == "init":
            args = ["init"]
        elif op == "submit":
            args = ["submit", os.path.join(W, "files", os.path.basename(str(st.get("manifest"))))]
        elif op == "run":
            args = ["run", "--until-idle"] + (["--max-steps", str(int(st["max_steps"]))] if "max_steps" in st else [])
        elif op == "recover":
            args = ["recover"]
        elif op == "stop":
            args = ["stop"]
        elif op == "halt":
            args = ["stop", "--halt"]
        else:
            emit({"step": i, "op": op, "rc": "invalid_op", "status": None})
            continue
        rc, _out, err = kb(args, env, int(st.get("timeout", 120)))
        src, sout, _ = kb(["status", "--json"], dict(base), 60)
        try:
            status = json.loads(sout)
        except ValueError:
            status = None
        emit({"step": i, "op": op, "rc": rc, "status_rc": src, "status": status,
              "stderr_tail": err.decode("utf-8", "replace")})
    emit({"done": True})


if __name__ == "__main__":
    main()
