#!/usr/bin/env python3
"""S06 fix: directory and file modes must survive umask 077; failure stderr is kept, escaped and bounded.

No root needed: privileged calls are replaced. Linux only (POSIX modes).
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True
G0 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "g0")


def load(name, rel):
    ld = importlib.machinery.SourceFileLoader(name, os.path.join(G0, rel))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ld))
    ld.exec_module(mod)
    return mod


S = load("kbsup_s06", "kb-supervisor")
E = load("kbevaltool_s06", os.path.join("lib", "kb_evaltool.py"))
fails = 0


def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  %s" % (detail,)))
    fails += not cond


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def modes(base, *rels):
    return [oct(mode(os.path.join(base, r))) for r in rels]


def read(path):
    with open(path, "rb") as f:
        return f.read()


def fake_stdin_to(path, limit):
    with open(path, "wb"):
        pass
    return 0, "x"


def done(rc, err=b""):
    return subprocess.CompletedProcess([], rc, b"", err)


@contextlib.contextmanager
def supervisor(run):
    """kb-supervisor with its directories in a temp dir and every privileged operation replaced."""
    tmp = tempfile.mkdtemp()
    with mock.patch.multiple(S, ATT=tmp, EVR=tmp, KB=tmp, LOCK=tmp + "/lock",
                             read_stdin_to=fake_stdin_to, user_proc_count=lambda user: 0), \
            mock.patch.object(S.shutil, "chown"), mock.patch.object(S.subprocess, "run", run), \
            contextlib.redirect_stdout(io.StringIO()):
        yield tmp
    shutil.rmtree(tmp)


def refused(fn, *args):
    try:
        fn(*args)
    except S.Refuse as e:
        return e.code
    return None


NOISY = b"\x1b[31m\xff\n" + b"x" * 10000 + b"TAIL\n"


def bounded_and_escaped(rec):
    return len(rec) == 4096 and all(32 <= c < 127 for c in rec) and rec.endswith(b"TAIL\\n")


os.umask(0o077)

tmp = tempfile.mkdtemp()
os.mkdir(tmp + "/plain", 0o711)
check("umask 077 is in effect: plain mkdir(0o711) yields 0700", mode(tmp + "/plain") == 0o700, oct(mode(tmp + "/plain")))
S.make_dir(tmp + "/d711", 0o711)
S.make_dir(tmp + "/d700", 0o700)
check("make_dir gives exactly the requested mode", modes(tmp, "d711", "d700") == ["0o711", "0o700"],
      modes(tmp, "d711", "d700"))
shutil.rmtree(tmp)

check("stderr record escapes control and non-ASCII bytes", S.stderr_record(b"\x1b\n\xff") == b"\\x1b\\n\\xff",
      S.stderr_record(b"\x1b\n\xff"))
check("stderr record keeps the last 4096 bytes", bounded_and_escaped(S.stderr_record(NOISY)))

with supervisor(lambda *a, **k: done(0)) as t:
    S.cmd_prepare("a1", "kb-claude")
    got = modes(t, "a1", "a1/meta", "a1/ws")
    check("prepare: attempt dir 0711, meta and ws 0700", got == ["0o711", "0o700", "0o700"], got)

with supervisor(lambda *a, **k: done(2, NOISY)) as t:
    code = refused(S.cmd_prepare, "a1", "kb-claude")
    check("prepare: failed extract is refused with a bounded, escaped record",
          code == 6 and bounded_and_escaped(read(t + "/a1/meta/prepare_failed")), code)

with supervisor(lambda cmd, **k: done(1, b"mkdir: denied\n") if "mkdir" in cmd else done(0)) as t:
    code = refused(S.cmd_prepare, "a1", "kb-claude")
    check("prepare: failed mkdir keeps its stderr",
          code == 6 and read(t + "/a1/meta/prepare_failed") == b"mkdir: denied\\n", code)

with supervisor(lambda cmd, **k: done(2, b"tar: denied\n") if "tar" in cmd else done(0)) as t:
    code = refused(S.cmd_sbx_run, "r1", "probe", "60", "512M", "16", "")
    got = modes(t, "r1", "r1/meta", "r1/scratch")
    check("sbx-run: run dir 0711, meta and scratch 0700", got == ["0o711", "0o700", "0o700"], got)
    check("sbx-run: failed extract keeps its stderr",
          code == 6 and read(t + "/r1/meta/extract_failed") == b"tar: denied\\n", code)

with supervisor(lambda *a, **k: done(1, NOISY)) as t:
    os.makedirs(t + "/a1/meta")
    with open(t + "/a1/meta/user", "w") as f:
        f.write("kb-claude")
    code = refused(S.cmd_launch, "a1", "claude", "60", "1G")
    check("launch: failed systemd-run keeps a bounded, escaped record",
          code == 6 and bounded_and_escaped(read(t + "/a1/meta/launch_failed")), code)

buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w") as tf:
    for name, bits in (("a/b/x.sh", 0o755), ("a/y.txt", 0o644)):
        ti = tarfile.TarInfo(name)
        ti.size, ti.mode = 1, bits
        tf.addfile(ti, io.BytesIO(b"1"))
    ti = tarfile.TarInfo("e")
    ti.type = tarfile.DIRTYPE
    tf.addfile(ti)
tmp = tempfile.mkdtemp()
os.mkdir(tmp + "/e")
buf.seek(0)
with mock.patch.object(E.sys, "stdin", SimpleNamespace(buffer=buf)), contextlib.redirect_stdout(io.StringIO()):
    rc = E.cmd_extract(SimpleNamespace(dest=tmp))
got = modes(tmp, "a", "a/b", "e", "a/b/x.sh", "a/y.txt")
check("evaltool extract: 0755 dirs (new and existing) and 0755/0644 files under umask 077",
      rc == 0 and got == ["0o755", "0o755", "0o755", "0o755", "0o644"], got)
check("evaltool extract: the destination itself is not widened", mode(tmp) == 0o700, oct(mode(tmp)))
shutil.rmtree(tmp)

sys.exit(1 if fails else 0)
