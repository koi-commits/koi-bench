#!/usr/bin/env python3
"""S06 fix: directory and file modes must survive umask 077 without following symlinks; failure stderr is kept,
escaped and bounded; unit marks live under KB, outside the unit's TemporaryFileSystem=/srv/kb.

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
    for kind in ("attempt", "evalrun"):      # made by kb-provision.sh on the target
        os.makedirs(tmp + "/marks/" + kind, 0o700)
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


def launched(t, aid):
    """A prepared attempt whose launch intent is on disk."""
    S.cmd_prepare(aid, "kb-claude")
    with open(t + "/%s/meta/intent" % aid, "wb"):
        pass


def write_marks(kind, rid, whats):
    """What the '+' hooks do."""
    with mock.patch.dict(os.environ, {"SERVICE_RESULT": "success"}):
        for what in whats:
            S.cmd_mark(kind, what, rid)


def with_hooks(rid, whats):
    """subprocess.run whose systemd-run leaves these evalrun marks."""
    def run(cmd, **k):
        if cmd[0] == "systemd-run":
            write_marks("evalrun", rid, whats)
        return done(0)
    return run


def raised(fn, *args):
    try:
        fn(*args)
    except OSError as e:
        return type(e).__name__
    return None


def sbx_run(rid):
    S.cmd_sbx_run(rid, "probe", "60", "512M", "16", "")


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

# Unit marks (S06 fix2): <KB>/marks/<attempt|evalrun>/<id>/{started,stopped}
BOTH = ("started", "stopped")

with supervisor(lambda *a, **k: done(0)) as t:
    got = [S.mark_dir("attempt", "a1"), S.mark_dir("evalrun", "r1")]
    check("marks: directory is derived from kind and id under KB",
          got == [t + "/marks/attempt/a1", t + "/marks/evalrun/r1"], got)
    users = (lambda x: S.mark_dir("attempt", x), lambda x: S.cmd_prepare(x, "kb-claude"), sbx_run,
             S.attempt_status, lambda x: S.cmd_mark("attempt", "started", x))
    for bad in ("", "..", "a/b", "../a1", "a1/..", "/a1"):
        got = [refused(fn, bad) for fn in users]
        check("marks: id %r is refused by mark_dir, prepare, sbx-run, status and _mark" % bad,
              got == [2] * len(users), got)
    got = [refused(S.cmd_mark, "job", "started", "a1"), refused(S.cmd_mark, "attempt", "intent", "a1")]
    check("_mark: unknown kind or mark name is refused", got == [2, 2], got)
    got = raised(S.cmd_mark, "attempt", "started", "a9")
    check("_mark: without the directory from prepare it fails and creates nothing",
          got == "FileNotFoundError" and os.listdir(t + "/marks/attempt") == [], got)

with supervisor(lambda *a, **k: done(0)) as t, mock.patch.object(S.time, "sleep"), \
        mock.patch.object(S, "make_dir", wraps=S.make_dir) as made:
    S.cmd_prepare("a1", "kb-claude")
    sbx_run("r1")
    write_marks("attempt", "a1", ["started"])
    got = [c.args for c in made.call_args_list if c.args[0].startswith(os.path.join(t, "marks"))]
    check("marks: id dirs are made by make_dir (umask-safe, does not follow symlinks)",
          got == [(S.mark_dir("attempt", "a1"), 0o700), (S.mark_dir("evalrun", "r1"), 0o700)], got)
    rels =("marks/attempt/a1", "marks/evalrun/r1", "marks/attempt/a1/started")
    got = modes(t, *rels)
    check("marks: id dirs 0700 and mark file 0600 under umask 077", got == ["0o700", "0o700", "0o600"], got)
    owners = [os.stat(os.path.join(t, r)).st_uid for r in rels]
    chowned = [c.args[0] for c in S.shutil.chown.call_args_list if c.args[0].startswith(os.path.join(t, "marks"))]
    check("marks: owned by the supervisor's own uid, never chowned",
          owners == [os.geteuid()] * 3 and not chowned, (owners, chowned))

with supervisor(lambda *a, **k: done(0)) as t:
    os.mkdir(t + "/outside", 0o700)
    os.symlink(t + "/outside", t + "/marks/attempt/a1")
    os.mkdir(t + "/marks/evalrun/r1")
    got = raised(S.cmd_prepare, "a1", "kb-claude")
    check("prepare: a symlink at the mark dir is refused, not followed, and no attempt is made",
          got == "FileExistsError" and os.listdir(t + "/outside") == [] and not os.path.exists(t + "/a1"), got)
    got = raised(sbx_run, "r1")
    check("sbx-run: a leftover mark dir is refused and no run is made",
          got == "FileExistsError" and not os.path.exists(t + "/r1"), got)

for whats, verdict in (((), "uncertain"), (("started",), "uncertain"), (("stopped",), "infra_error"),
                       (BOTH, "exited")):
    with supervisor(lambda *a, **k: done(0)) as t:
        launched(t, "a1")
        write_marks("attempt", "a1", whats)
        st = S.attempt_status("a1")
        got = (st["verdict"], st["started"], st["stopped"] and st["stopped"]["service_result"])
        check("status: marks %s give %s" % (list(whats), verdict),
              got == (verdict, "started" in whats, "success" if "stopped" in whats else None), got)

with supervisor(lambda *a, **k: done(0)) as t:
    S.cmd_prepare("a1", "kb-claude")
    write_marks("attempt", "a1", BOTH)
    got = S.attempt_status("a1")["verdict"]
    check("status: marks without an intent are not_launched", got == "not_launched", got)

with supervisor(lambda *a, **k: done(0)) as t:
    launched(t, "a1")
    for what in BOTH:
        with open(os.path.join(t, "a1", "meta", what), "wb") as f:
            f.write(b"{}")
    st = S.attempt_status("a1")
    got = (st["verdict"], st["started"], st["stopped"])
    check("status: files at the old place in meta are not read", got == ("uncertain", False, None), got)

for whats in ((), BOTH):
    out = []
    with supervisor(lambda *a, **k: done(0)) as t, mock.patch.object(S, "emit", out.append), \
            mock.patch.object(S, "collect_tree", lambda *a: ("ok", 1024, "x", 0)):
        launched(t, "a1")
        write_marks("attempt", "a1", whats)
        with mock.patch.object(S, "unit_props", lambda unit, props: {"ActiveState": "active"}):
            code = refused(S.cmd_collect, "a1", "4096")
        S.cmd_collect("a1", "4096")
        check("collect: marks %s: refused while active, collected once stopped and clean" % list(whats),
              code == 4 and out[-1]["status"] == "ok", (code, out[-1]))

for whats in ((), ("started",), ("stopped",), BOTH):
    out = []
    with supervisor(with_hooks("r1", whats)) as t, mock.patch.object(S, "emit", out.append), \
            mock.patch.object(S.time, "sleep"):
        sbx_run("r1")
        got = (out[0]["started"], out[0]["stopped"] and out[0]["stopped"]["service_result"])
        check("sbx-run: result reports marks %s" % list(whats),
              got == ("started" in whats, "success" if "stopped" in whats else None), got)
        got = (sorted(os.listdir(t + "/marks/evalrun/r1")), sorted(os.listdir(t + "/r1/meta")))
        check("sbx-run: marks %s are only in the mark dir" % list(whats),
              got[0] == sorted(whats) and not set(got[1]) & set(BOTH), got)

old = []
for root, dirs, files in os.walk(G0):
    dirs[:] = [d for d in dirs if d != "__pycache__"]
    old += [f for f in files if any(x in read(os.path.join(root, f)) for x in (b"meta/started", b"meta/stopped"))]
check("g0/ no longer refers to meta/started or meta/stopped", not old, old)
check("provision makes the mark parents as 0700 dirs",
      b"install -d -m 0700 /var/lib/kb/marks /var/lib/kb/marks/attempt /var/lib/kb/marks/evalrun\n"
      in read(os.path.join(G0, "kb-provision.sh")))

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
