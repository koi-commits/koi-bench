#!/usr/bin/env python3
"""S06 fix: directory and file modes must survive umask 077 without following symlinks; failure stderr is kept,
escaped and bounded.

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
# Opening a symlink with O_DIRECTORY | O_NOFOLLOW fails with ENOTDIR or ELOOP.
LINK = ("NotADirectoryError", "OSError")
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
    # __stdout__: some checks run while stdout is redirected, and the CI log must list every one of them.
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  %s" % (detail,)), file=sys.__stdout__)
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


def extract(dest, entries):
    """cmd_extract on a tar of (name, mode) files and (name, None) dirs: its exit code or the exception name."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, bits in entries:
            ti = tarfile.TarInfo(name)
            if bits is None:
                ti.type = tarfile.DIRTYPE
                tf.addfile(ti)
            else:
                ti.size, ti.mode = 1, bits
                tf.addfile(ti, io.BytesIO(b"1"))
    buf.seek(0)
    with mock.patch.object(E.sys, "stdin", SimpleNamespace(buffer=buf)), contextlib.redirect_stdout(io.StringIO()):
        try:
            return E.cmd_extract(SimpleNamespace(dest=dest))
        except OSError as e:
            return type(e).__name__


@contextlib.contextmanager
def tree():
    """An extraction root next to an outside dir (0700) and an outside file (0600)."""
    base = os.path.realpath(tempfile.mkdtemp())
    t = SimpleNamespace(dest=base + "/dest", outdir=base + "/outdir", outfile=base + "/outfile")
    os.mkdir(t.dest)
    os.mkdir(t.outdir)
    with open(t.outfile, "wb") as f:
        f.write(b"keep")
    os.chmod(t.outdir, 0o700)
    os.chmod(t.outfile, 0o600)
    yield t
    shutil.rmtree(base)


def outside_untouched(t):
    return (mode(t.outdir), os.listdir(t.outdir), mode(t.outfile), read(t.outfile)) == (0o700, [], 0o600, b"keep")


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
os.mkdir(tmp + "/outside")
with mock.patch.object(S.os, "mkdir", lambda path, bits: os.symlink(tmp + "/outside", path)):
    try:
        S.make_dir(tmp + "/swapped", 0o711)
        got = "accepted"
    except OSError as e:
        got = type(e).__name__
check("make_dir: a symlink in place of the new dir is refused and its target keeps its mode",
      got in LINK and mode(tmp + "/outside") == 0o700, (got, oct(mode(tmp + "/outside"))))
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

with tree() as t:
    os.mkdir(t.dest + "/e")
    got = extract(t.dest, [("a/b/x.sh", 0o755), ("a/y.txt", 0o644), ("t.txt", 0o644), ("e", None)])
    seen = modes(t.dest, "a", "a/b", "e", "a/b/x.sh", "a/y.txt", "t.txt")
    check("evaltool extract: 0755 dirs (new and existing) and 0755/0644 files under umask 077",
          got == 0 and seen == ["0o755", "0o755", "0o755", "0o755", "0o644", "0o644"], (got, seen))
    check("evaltool extract: the destination itself is not widened", mode(t.dest) == 0o700, oct(mode(t.dest)))

with tree() as t:
    os.symlink(t.outdir, t.dest + "/e")
    got = extract(t.dest, [("e", None)])
    check("evaltool extract: a dir entry on a symlink leaving the root fails, outside unchanged",
          got in LINK and outside_untouched(t), got)

with tree() as t:
    os.symlink(t.outfile, t.dest + "/x.sh")
    got = extract(t.dest, [("x.sh", 0o755)])
    check("evaltool extract: a file entry on a symlink leaving the root fails, outside unchanged",
          got == "FileExistsError" and outside_untouched(t), got)

with tree() as t:
    os.symlink(t.outdir, t.dest + "/a")
    got = extract(t.dest, [("a/y.txt", 0o644)])
    check("evaltool extract: a parent that is a symlink leaving the root fails, outside unchanged",
          got == 1 and outside_untouched(t), got)

for name, bits in (("l", None), ("l/z.txt", 0o644)):
    with tree() as t:
        os.mkdir(t.dest + "/real")
        os.symlink(t.dest + "/real", t.dest + "/l")
        got = extract(t.dest, [(name, bits)])
        check("evaltool extract: a symlink inside the root is not followed either (entry %s)" % name,
              got in LINK and mode(t.dest + "/real") == 0o700 and os.listdir(t.dest + "/real") == [], got)

with tree() as t:
    with open(t.dest + "/y", "wb"):
        pass
    got = extract(t.dest, [("y", None)])
    check("evaltool extract: a dir entry on a regular file fails and leaves its mode",
          got == "NotADirectoryError" and mode(t.dest + "/y") == 0o600, got)

sys.exit(1 if fails else 0)
