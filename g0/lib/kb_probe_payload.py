#!/usr/bin/python3 -I
"""kb_probe_payload v0.1.0-rc5 -- trusted G0 probe payload. Runs INSIDE the evaluation sandbox.
Reads /work/params.json {"test": ...} and prints JSON lines. The outer probe decides pass/fail.
"""
import json
import os
import socket
import sys
import time


def emit(o):
    sys.stdout.write(json.dumps(o, sort_keys=True) + "\n")
    sys.stdout.flush()


def main():
    with open("/work/params.json") as f:
        p = json.load(f)
    t = p.get("test")
    if t == "ok":
        emit({"test": "ok", "value": "ok"})
    elif t == "fs":
        for path in p["paths"]:
            try:
                os.listdir(path)
                vis = True
            except OSError:
                vis = os.path.exists(path)
            emit({"test": "fs", "path": path, "visible": vis})
    elif t == "net":
        try:
            socket.create_connection((p["host"], int(p["port"])), timeout=3).close()
            emit({"test": "net", "connected": True})
        except OSError as e:
            emit({"test": "net", "connected": False, "errno": e.errno})
    elif t == "usrwrite":
        try:
            open("/usr/kb-probe-write", "w").close()
            emit({"test": "usrwrite", "writable": True})
        except OSError:
            emit({"test": "usrwrite", "writable": False})
    elif t == "fork":
        n = 0
        for _ in range(int(p.get("target", 600))):
            try:
                pid = os.fork()
            except OSError:
                break
            if pid == 0:
                time.sleep(30)
                os._exit(0)
            n += 1
        emit({"test": "fork", "spawned": n})
    elif t == "mem":
        b = bytearray(int(p["mb"]) * 1024 * 1024)
        b[::4096] = b"x" * len(b[::4096])
        emit({"test": "mem", "allocated_mb": int(p["mb"])})
    elif t == "disk":
        written, err = 0, None
        try:
            for i in range(int(p["files"])):
                with open("/work/fill-%d" % i, "wb") as f:
                    for _ in range(int(p["mb_per_file"])):
                        f.write(b"\0" * (1 << 20))
                        written += 1
        except OSError as e:
            err = e.errno
        emit({"test": "disk", "written_mb": written, "errno": err})
    elif t == "stdout":
        chunk = "y" * 1023 + "\n"
        for _ in range(int(p["mb"]) * 1024):
            sys.stdout.write(chunk)
        sys.stdout.flush()
    else:
        emit({"test": "unknown"})


if __name__ == "__main__":
    main()
