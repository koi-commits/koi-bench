# ADR-003：G1 验收合同补充与门禁解耦

- 状态：提议（技术负责人裁定，待副负责人 ChatGPT 评审）
- 决策人：koi；起草：Claude Code（按技术负责人裁定 CC-010 整理）；评审：ChatGPT
- 日期：2026-12-09
- 范围：补充 G1 验收合同中规范未写死、而验收场景依赖的几项可观测行为（A 节），并修订门禁的依赖关系（B 节）。不改变总体架构、威胁模型和既有安全门禁。本文批准的是合同与门禁设计，不代表代码已验收，也不授权真实账户接入或无人值守执行。
- 优先级：ADR-003 > ADR-002 > ADR-001 > 基础规范文本（见 `docs/spec/FROZEN.md`）。

## 背景

- PR #50（O07 验收场景集）的跨家族审查（ChatGPT，CX-008）逐条核对了作者列出的"规范没有写死、而场景依赖的前提"。结论为 b（只有唯一合理读法，应写入补充）或 c（存在多种合理读法，场景不应依赖）的各项，需要先把合同写清楚，场景才能据此断言。
- PR #51（I01 门禁修订）的实现过程暴露了三处与基础规范 §8.2 的冲突：G2 与 G1 的依赖形成循环；两个接口文件的格式没有定义；`deadlines.json` 的字段名与含义。技术负责人已裁定接受这三项偏差，需要写入 ADR。

## A. G1 验收合同补充

### A1. 超时预算

编排器从环境变量读取两个超时：

| 变量 | 含义 | 默认 | 允许范围 |
|---|---|---|---|
| `KB_EVAL_TIMEOUT_S` | evaluator 单次调用的超时（秒） | 120 | 1–300 |
| `KB_HALT_CONFIRM_TIMEOUT_S` | halt-status 轮询的总时限（秒） | 60 | 1–300 |

- 超出范围或格式非法时，**启动即以退出码 2 失败**。
- 场景必须通过执行器显式设置这两个值，不得依赖默认值。
- 这两个变量属于 §6.1 的环境变量，是对 ADR-002 B4、B1 中"上限写入配置"的具体化。
- 推论（起草人补充，待评审确认）：§6.5 规定场景步骤的 `env` 只允许 `KB_CRASHPOINT` 和 `KB_NOW`，场景因此无法设置上述两个变量。要使"场景通过执行器显式设置"成立，`env` 的白名单须扩展为 `KB_CRASHPOINT`、`KB_NOW`、`KB_EVAL_TIMEOUT_S`、`KB_HALT_CONFIRM_TIMEOUT_S`；`kb_evaltool` 的场景校验与 `kb_scenario_exec` 的 `STEP_ENV` 同步修改，属于验收设施的 tcb 改动，另开 PR。

### A2. 重试次数

场景必须在 manifest 中显式写出 `limits`，不得依赖默认重试次数。重试行为遵守 §5.4 中按失败类别区分的规则。

### A3. deadline_at 格式

`deadline_at` 与 `KB_NOW` 的格式相同：RFC 3339，精确到秒，必须带时区（`Z` 或 `±HH:MM`），不允许小数秒。不合规时按输入非法处理（退出码 2）。

- 适用范围：本条只适用于 manifest 中的 `deadline_at` 和 `KB_NOW`。规范 §5.8 中由 koi 在宿主提示里手工输入的重置时间格式（`yyyy-MM-dd HH:mm ±hh:mm`）是另一个字段，不受本条影响，仍按 §5.8 处理。
- 大小写与分隔符：日期与时间之间必须用大写 `T`；UTC 必须写成大写 `Z`；小写 `t`、小写 `z` 和空格分隔都不合法，按输入非法处理（退出码 2）。

### A4. HALT 未确认的可观测契约（补充 ADR-002 B1）

- 可信告警（`canary_hit`、`secret_fingerprint_hit`）导致的 job 状态为 `quarantined(security_alert)`。
- HALT 在 `KB_HALT_CONFIRM_TIMEOUT_S` 内确认生效时：`status --json` 的顶层 `halt` 为 `{"requested": true, "confirmed": true}`，编排器停止调度，退出码 0。
- 未确认时：顶层 `halt` 为 `{"requested": true, "confirmed": false, "reason": "halt_unconfirmed"}`，编排器停止一切启动和调度，退出码 1（§6.1 的"内部错误"）。

### A5. 当前步骤阻塞

§5.4 中映射为 `blocked` 的失败类别出现时，job 状态为 `blocked(<类别>)`，例如额度耗尽时为 `blocked(quota_exhausted)`，策略拒绝时为 `blocked(policy_denied)`；具体类别以 §5.4 的映射为准。

## B. 门禁解耦

本节修订基础规范 §8.2 第 558 行（"G2 启动前必须读到 `G1_PASS`；Pilot 启动前必须读到 `G1_PASS`"），以及 `docs/spec/FROZEN.md` 中 `deadlines.json` 一项。

### B1. G2 不再要求 G1_PASS

G2 要求 relay-gate 中除"Development Set 冻结"以外的全部条件，并且至少有一个 provider 被放行。

理由：G2 正是产出 Development Set 的阶段，若要求包含"Development Set 冻结"的 relay-gate，会形成循环；ADR-001 第 6 条已经把真实 Pilot 与编排器解耦，G2 同理。

### B2. Pilot 只要求 relay-gate

Pilot 按 ADR-001 第 6 条，只要求 `relay-gate.json`（包含 Development Set 冻结），不要求 `G1_PASS`。

### B3. 接口文件格式

`reports/supervisor-acceptance.json`（I02 写出）与 `reports/e01-verification.json`（I03 写出）均为：

```json
{"schema_version":"0.1","status":"PASS","tcb_digest":"<当前 TCB 摘要>"}
```

键集合严格相等，不允许多余或缺失的键。I02、I03 必须按此格式写出。

### B4. deadlines.json

- 字段 `deadlines_raw` 改为 `provider_limits_raw`。
- 有效截止时间 = min(授权窗口, provider 使用限制)（与 ADR-001 第 4 条一致）。
- 在 `docs/spec/FROZEN.md` 中注明这一项已被 ADR-003 修订。

## 影响

- PR #50（O07）依赖本 ADR 的 A 节，必须在本 ADR 合并后再合并。
- PR #51（I01）已按 B 节实现；B3 的接口格式由 I02、I03 承接。
- 本 ADR 不修改基础规范文本，以保持哈希一致（见 `docs/spec/FROZEN.md`）。
