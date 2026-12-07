# 规范 v0.1.0（冻结）

规范 v0.1.0 由以下两部分组成：

| 组成 | 文件 | SHA-256 |
|---|---|---|
| 基础文本 | `g0/spec/koi-bench-spec.md`（rc5 原文；文件头仍写着 "rc5"，以保持与基线哈希一致） | `809711acc5ea641214e2f81ac2371bc53e8ddd3152558d50db590df2f5db1e9e` |
| 修订 | `docs/adr/ADR-001-incremental-development.md` | 见 git 历史 |
| 修订 | `docs/adr/ADR-002-orchestrator-interfaces.md`（编排器外部接口：collect.artifact_path、§6.6 evaluator 契约、验收设施） | 见 git 历史 |

## 优先级

优先级：ADR-002 > ADR-001 > 基础文本。ADR-001 与基础文本冲突时，以 ADR-001 为准。主要冲突有三处：

- §8.2 的 S1–S6 不再作为开发路径；
- R5-05 中"Pilot 需要 G1_PASS"的规定，改为两个门禁；
- `deadlines.json` 的含义改变。

## 修改途径

之后只有两种方式能修改规范：新的 ADR，或 G0 的实测证据（证据附在 PR 中）。

## 适用范围

冻结的是设计，不代表批准任何真实执行。
