#!/usr/bin/env python3
"""Validate tools/backlog_source.py and generate backlog/issues.json + backlog/BACKLOG.md.
Fails (exit 1) on: duplicate keys, unknown deps or labels, cycles, a dependency in a LATER milestone,
an issue without acceptance criteria, or a needs:koi item missing from human-step listing."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backlog_source import ISSUES, LABELS, MILESTONES, STD_EVIDENCE  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
errors = []
keys = [i["key"] for i in ISSUES]
by = {i["key"]: i for i in ISSUES}
ms_index = {m[0]: n for n, m in enumerate(MILESTONES)}
ms_title = {m[0]: m[1] for m in MILESTONES}
label_names = {l[0] for l in LABELS}

if len(keys) != len(set(keys)):
    errors.append("duplicate keys")
for i in ISSUES:
    for d in i["deps"]:
        if d not in by:
            errors.append("%s: unknown dependency %s" % (i["key"], d))
        elif ms_index[by[d]["ms"]] > ms_index[i["ms"]]:
            errors.append("%s (%s) depends on later milestone item %s (%s)" % (i["key"], i["ms"], d, by[d]["ms"]))
    for l in i["labels"]:
        if l not in label_names:
            errors.append("%s: unknown label %s" % (i["key"], l))
    if not i.get("accept"):
        errors.append("%s: no acceptance criteria" % i["key"])

# topological order (also detects cycles)
order, state = [], {}


def visit(k, path=()):
    if state.get(k) == 2:
        return
    if state.get(k) == 1:
        errors.append("cycle: " + " -> ".join(path + (k,)))
        return
    state[k] = 1
    for d in by[k]["deps"]:
        if d in by:
            visit(d, path + (k,))
    state[k] = 2
    order.append(k)


for k in keys:
    visit(k)

# role separation is a process rule; record which keys must have different author families
impl = [i["key"] for i in ISSUES if "role:implementation" in i["labels"] and i["ms"] == "M2"]
acc = [i["key"] for i in ISSUES if "role:acceptance" in i["labels"] and i["ms"] == "M2"]

if errors:
    print("\n".join(errors))
    sys.exit(1)


def body(i):
    deps = ", ".join(i["deps"]) or "无"
    lines = ["## 目标", i["title"], "", "## 起点", i["start"], "", "## 依赖", deps, "", "## 验收标准"]
    lines += ["- [ ] " + a for a in i["accept"]]
    if i.get("target"):
        lines += ["", "## 预期结束状态", i["target"]]
    lines += ["", "## 交付证据"] + ["- [ ] " + e for e in STD_EVIDENCE]
    notes = []
    if "needs:koi" in i["labels"]:
        notes.append("需要 koi 本人操作或批准，Agent 不得领取或代为执行。")
    if "role:acceptance" in i["labels"]:
        notes.append("验收方票：作者不得是同一模块实现方票的作者（不同模型家族）。")
    if "role:implementation" in i["labels"]:
        notes.append("实现方票：不得修改 role:acceptance 产物、可信判定代码与冻结规范。")
    if "tcb" in i["labels"]:
        notes.append("触及可信基：需跨家族审查并由 koi 批准合并。")
    if "type:verify" in i["labels"]:
        notes.append("rc5 已实现：本票只审查与复测，不重写。")
    notes.append("禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。")
    lines += ["", "## 约束"] + ["- " + n for n in notes]
    return "\n".join(lines) + "\n"


os.makedirs(os.path.join(ROOT, "backlog"), exist_ok=True)
doc = {"status": "final_draft_not_published", "version": "1.3",
       "milestones": {m[0]: {"title": m[1], "description": m[2]} for m in MILESTONES},
       "labels": [{"name": l[0], "color": l[1], "description": l[2]} for l in LABELS],
       "role_separation": {"implementation": impl, "acceptance": acc},
       "issues": [{"key": i["key"], "title": "[%s] %s" % (i["key"], i["title"]),
                   "milestone": ms_title[i["ms"]], "labels": i["labels"], "depends_on": i["deps"],
                   "body": body(i)} for i in ISSUES]}
with open(os.path.join(ROOT, "backlog", "issues.json"), "w", encoding="utf-8", newline="\n") as f:
    json.dump(doc, f, ensure_ascii=False, indent=2)

md = ["# koi-bench Backlog v1.3", "",
      "由 `tools/backlog_source.py` 生成（`python3 tools/gen_backlog.py`），请勿手改本文件。", "",
      "## 里程碑", ""]
md += ["- **%s %s**：%s" % m for m in MILESTONES]
md += ["", "## 依赖顺序（拓扑序）", "", "```"]
for k in order:
    i = by[k]
    md.append("%-5s %-3s %-38s <- %s" % (k, i["ms"], i["title"][:38], ", ".join(i["deps"]) or "-"))
md += ["```", "", "## 并行性", "",
       "- P02 完成后，M1 的 S01–S05、M2、M3 三条线可同时领取。",
       "- M2 内：实现线 O01→O02→{O04,O06}→O05 与验收线 O03→O07 并行，汇合于 O08。",
       "- M3 内：B01→B03→B02a–f（六题可并行）→B05；B04 可与 B02 并行。",
       "- I01（relay 门禁代码）是离线票，P02 后即可领取。",
       "- 真实 Pilot：S07 → I02 → I04（同时需要 B05）；不等待编排器（O08）。编排器的实机复跑 I03 与 Pilot 互不阻塞。", "",
       "## 需要 koi 本人的票", ""]
md += ["- %s %s" % (i["key"], i["title"]) for i in ISSUES if "needs:koi" in i["labels"]]
md += ["", "## 角色分离（M2）", "", "- 实现方：" + ", ".join(impl), "- 验收方：" + ", ".join(acc),
       "- 固定分工：实现方 = Codex，验收方 = Claude Code；O08 由 CI 中的可信判定代码执行。", "", "## 票据", ""]
for i in ISSUES:
    md += ["### %s · %s" % (i["key"], i["title"]), "",
           "`%s` · %s · 依赖：%s" % (i["ms"], " · ".join("`%s`" % l for l in i["labels"]), ", ".join(i["deps"]) or "无"), "",
           body(i).replace("## ", "#### ")]
with open(os.path.join(ROOT, "backlog", "BACKLOG.md"), "w", encoding="utf-8", newline="\n") as f:
    f.write("\n".join(md))
print("OK: %d issues, %d milestones, %d labels; topological order: %s" % (len(ISSUES), len(MILESTONES), len(LABELS), " ".join(order)))
