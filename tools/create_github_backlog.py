#!/usr/bin/env python3
"""Import backlog/issues.json into GitHub with the GitHub CLI (gh). DRY-RUN unless --apply.

Modes (spec: ADR-001, final review item 4):
  create   First import. Creates labels, milestones and issues. Refuses to run if ANY "[KEY]" issue already
           exists (use resume). After all issues exist, rewrites the dependency line of the issues it created.
  resume   Recovery after a failed create. Creates only missing issues, never edits an existing issue body
           except to fill in the dependency line of issues recorded in the state file as created-but-unlinked.
  update   Explicit later update of selected issues: --keys K1,K2. Shows a diff; refuses to overwrite a body
           that was edited on GitHub since import (hash mismatch) unless --overwrite-edited is given.
Dependency numbers: if any dependency KEY has no issue number, the script reports an error and edits nothing.
State: backlog/import-state.json  {KEY: {"number": N, "linked": bool, "body_sha256": "..."}}

  python3 tools/create_github_backlog.py --repo OWNER/NAME --mode create              # dry run
  python3 tools/create_github_backlog.py --repo OWNER/NAME --mode create --apply      # koi only
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
STATE = os.path.join(ROOT, "backlog", "import-state.json")
KEY_RE = re.compile(r"^\[([A-Za-z0-9]+)\]")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class GH:
    def __init__(self, repo, apply):
        self.repo, self.apply = repo, apply

    def read(self, args):
        r = subprocess.run(["gh"] + args, capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("gh read failed: %s\n%s" % (" ".join(args[:3]), r.stderr))
        return r.stdout

    def write(self, args, what):
        if not self.apply:
            print("DRY-RUN " + what)
            return ""
        r = subprocess.run(["gh"] + args, capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("gh write failed (%s):\n%s\nState saved; re-run with --mode resume." % (what, r.stderr))
        return r.stdout


def remote_issues(gh):
    out = {}
    if not gh.repo:
        return out
    for it in json.loads(gh.read(["issue", "list", "--repo", gh.repo, "--state", "all", "--limit", "1000",
                                  "--json", "number,title,body"])):
        m = KEY_RE.match(it["title"])
        if m:
            if m.group(1) in out:
                sys.exit("duplicate remote issues for key %s; fix manually first" % m.group(1))
            out[m.group(1)] = it
    return out


def linked_body(issue, numbers):
    missing = [d for d in issue["depends_on"] if d not in numbers]
    if missing:
        raise KeyError("missing issue numbers for dependencies of %s: %s" % (issue["key"], ", ".join(missing)))
    refs = ", ".join("#%d (%s)" % (numbers[d], d) for d in issue["depends_on"]) or "无"
    return re.sub(r"## 依赖\n[^\n]*", lambda _: "## 依赖\n" + refs, issue["body"], count=1)


def load_state():
    return json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {}


def save_state(state, apply):
    if apply:
        with open(STATE, "w", encoding="utf-8", newline="\n") as f:
            json.dump(state, f, indent=1, sort_keys=True)


def ensure_labels_milestones(gh, data):
    for l in data["labels"]:
        gh.write(["label", "create", l["name"], "--color", l["color"], "--description", l["description"],
                  "--force", "--repo", gh.repo], "label %s" % l["name"])
    existing = set()
    if gh.apply:
        existing = {m["title"] for m in json.loads(gh.read(["api", "repos/%s/milestones?state=all&per_page=100" % gh.repo]))}
    for key, m in data["milestones"].items():
        if m["title"] not in existing:
            gh.write(["api", "repos/%s/milestones" % gh.repo, "-f", "title=" + m["title"],
                      "-f", "description=%s %s" % (key, m["description"])], "milestone %s" % m["title"])


def create_missing(gh, data, remote, state):
    numbers = {k: v["number"] for k, v in remote.items()}
    for it in data["issues"]:
        if it["key"] in numbers:
            continue
        out = gh.write(["issue", "create", "--repo", gh.repo, "--title", it["title"], "--body", it["body"],
                        "--milestone", it["milestone"], "--label", ",".join(it["labels"])], "create %s" % it["title"])
        m = re.search(r"/issues/(\d+)", out)
        if m:
            numbers[it["key"]] = int(m.group(1))
            state[it["key"]] = {"number": numbers[it["key"]], "linked": False, "body_sha256": sha(it["body"])}
            save_state(state, gh.apply)
    return numbers


def link_created(gh, data, numbers, state):
    """Fill dependency numbers ONLY into issues this tool created and has not linked yet."""
    todo = [it for it in data["issues"] if state.get(it["key"], {}).get("linked") is False]
    bodies = {}
    for it in todo:
        bodies[it["key"]] = linked_body(it, numbers)          # raises before any edit if a number is missing
    for it in todo:
        gh.write(["issue", "edit", str(numbers[it["key"]]), "--repo", gh.repo, "--body", bodies[it["key"]]],
                 "link dependencies of %s" % it["key"])
        state[it["key"]].update(linked=True, body_sha256=sha(bodies[it["key"]]))
        save_state(state, gh.apply)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--mode", required=True, choices=["create", "resume", "update"])
    p.add_argument("--keys", default="")
    p.add_argument("--overwrite-edited", action="store_true")
    p.add_argument("--apply", action="store_true")
    a = p.parse_args()
    data = json.load(open(os.path.join(ROOT, "backlog", "issues.json"), encoding="utf-8"))
    gh = GH(a.repo, a.apply)
    remote = remote_issues(gh) if a.apply else {}
    state = load_state()

    try:
        if a.mode == "create":
            if remote or state:
                if not a.apply:
                    sys.exit("create refused: local import state exists (dry-run does not read GitHub). Use --mode resume.")
                sys.exit("create refused: issues or import state already exist (%d remote). Use --mode resume."
                         % len(remote))
            ensure_labels_milestones(gh, data)
            numbers = create_missing(gh, data, remote, state)
            if not a.apply:
                numbers = {it["key"]: n + 1 for n, it in enumerate(data["issues"])}   # simulated numbers
                for it in data["issues"]:
                    linked_body(it, numbers)
                print("DRY-RUN would link dependencies of %d issues" % sum(1 for it in data["issues"] if it["depends_on"]))
            else:
                link_created(gh, data, numbers, state)
        elif a.mode == "resume":
            if not a.apply:
                print("resume needs --apply to read remote state; nothing done")
                return
            ensure_labels_milestones(gh, data)
            numbers = create_missing(gh, data, remote, state)
            link_created(gh, data, numbers, state)
        else:
            keys = [k for k in a.keys.split(",") if k]
            if not keys:
                sys.exit("update requires --keys")
            by = {it["key"]: it for it in data["issues"]}
            numbers = {k: v["number"] for k, v in remote.items()}
            for k in keys:
                if k not in by or k not in remote:
                    sys.exit("update: %s is not both in issues.json and on GitHub" % k)
                new = linked_body(by[k], numbers)
                cur = remote[k]["body"] or ""
                recorded = state.get(k, {}).get("body_sha256")
                if recorded and sha(cur) != recorded and not a.overwrite_edited:
                    sys.exit("update refused for %s: edited on GitHub since import (use --overwrite-edited)" % k)
                print("".join(difflib.unified_diff(cur.splitlines(True), new.splitlines(True), "github/" + k, "backlog/" + k)))
                gh.write(["issue", "edit", str(remote[k]["number"]), "--repo", gh.repo, "--body", new], "update %s" % k)
                state.setdefault(k, {"number": remote[k]["number"], "linked": True})["body_sha256"] = sha(new)
                save_state(state, gh.apply)
    except KeyError as e:
        sys.exit("ERROR: %s (nothing was edited)" % e)
    if not a.apply:
        print("\nDry run only. Review the plan above, then re-run with --apply (koi only).")


if __name__ == "__main__":
    main()
