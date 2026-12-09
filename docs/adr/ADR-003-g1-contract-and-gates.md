# ADR-003：G1 验收合同补充与门禁解耦

- 状态：已接受（副负责人 ChatGPT 最终复评 ACCEPT，2026-12-09）
- 决策人：koi；起草：Claude Code（按技术负责人裁定 CC-010 整理）；评审：ChatGPT
- 日期：2026-12-09；修订 2 纳入副负责人评审 AM01–AM03、B4 澄清、A01 豁免和 D03 归属规则（CC-012）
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

### A1 补充：历史正对照 A01 的豁免

A01（`tests/scenario.json`）是历史正对照，**豁免**"显式写出 limits"（A2）和"显式设置两个超时环境变量"（A1）的要求。其他所有 public 场景都不豁免。

### A5. 当前步骤阻塞

§5.4 中映射为 `blocked` 的失败类别出现时，job 状态为 `blocked(<类别>)`，例如额度耗尽时为 `blocked(quota_exhausted)`，策略拒绝时为 `blocked(policy_denied)`；具体类别以 §5.4 的映射为准。

### A6. confirm-findings 接口错误的归属

confirm-findings 的接口错误（包括 `review_artifact_hash`、`target_artifact_hash` 绑定不符），`failure_category=unclassified` 记录在**被确认的那个审查 attempt** 上，即提交该审查产物的 reviewer attempt，不追溯改写 builder 的记录。为了让场景能确定地定位该 attempt：`status --json` 中每个 job 的 `attempts` 数组**按创建顺序升序排列**，每个 attempt 都带有 `role` 字段，取值与 §4.2 的角色一致（`builder`、`reviewer`）。规范 §6.2 的 attempt 字段里只有 `stage`，没有 `role`，所以 `role` 是 **ADR-003 新增**的字段。场景用"下标 + `role` 同时断言"：脚本序列确定时 attempt 的位置确定，下标猜错时 `role` 断言本身就会失败，不会误判合规实现。

## C. job 状态的合法集合

规范 §5.1 第 248 行要求 `blocked(reason)`、`quarantined(reason)` 必须带原因。本节把它写成封闭集合，oracle O7 与所有验收组件按此判定。

1. 不带原因的状态只允许：`queued`、`active`、`promoted`、`failed`、`cancelled`。
2. `blocked` 与 `quarantined` **必须带原因**，写成 `blocked(<原因>)`、`quarantined(<原因>)`；不带原因的写法不再合法。
3. 原因名只允许小写字母、数字和下划线（`[a-z0-9_]+`）；括号内不允许空白、嵌套或空串。
4. 原因取自下面的封闭集合；集合之外的原因不合法。要增加原因，须通过新的 ADR。

| 状态 | 原因 | 出处 |
|---|---|---|
| `blocked` | `auth` | 规范 §5.4 第 295 行（`auth_error` → `blocked(auth)`） |
| `blocked` | `quota_exhausted` | 规范 §5.4 第 294 行（当前步骤阻塞）；ADR-003 A5 |
| `blocked` | `policy_denied` | 规范 §5.4 第 298 行；ADR-003 A5 |
| `blocked` | `deadline_guard` | 规范 §5.4 第 298 行 |
| `blocked` | `unresolved_defect` | 规范 §5.5 第 307 行 |
| `blocked` | `reviewer_conflict` | 规范 §5.5 第 305 行只说"转为 `blocked`"：**ADR-003 命名** |
| `blocked` | `review_limit` | 规范 §4.2 第 143 行（最多 `max_review_rounds` 轮）只说有上限：**ADR-003 命名** |
| `quarantined` | `security_alert` | ADR-002 B1（第 85 行）；ADR-003 A4 |
| `quarantined` | `security_claim` | 规范 §4.5 第 188 行与 ADR-002 B3（第 139 行）：Agent 声称或审查复核后尚未排除的安全风险，只说 `quarantined`：**ADR-003 命名** |
| `quarantined` | `integrity` | 规范 §5.7 第 348 行 |
| `quarantined` | `logic_error` | 规范 §5.7 第 350 行 |

5. 兼容规则：不带原因的 `blocked`、`quarantined` 不再被接受（包括旧的 fake 输出）；不能把 oracle 放宽为任意括号字符串，也不能关闭 oracle。
6. 本节的 oracle 同步由单独的 tcb PR 完成（`[ADR-003] tcb: oracle O7 accepts reasoned job statuses`），须在本 ADR 合并后再合并。

## B. 门禁解耦

本节修订基础规范 §8.2 第 558 行（"G2 启动前必须读到 `G1_PASS`；Pilot 启动前必须读到 `G1_PASS`"），以及 `docs/spec/FROZEN.md` 中 `deadlines.json` 一项。

### B1. G2 不再要求 G1_PASS

G2 要求 relay-gate 中除"Development Set 冻结"以外的全部条件，并且至少有一个 provider 被放行。

**"至少一个 provider 被放行"只是阶段开始的条件。每一次真实启动之前**，都必须实时复核：该 provider 的 C01–C08 与停用状态、当前共同门禁的证据、授权、TCB，以及适用产物的完整性（重新计算实际字节的哈希，而不是读缓存的哈希文本）。未获准的 provider 跳过，并记录为"未覆盖"。

理由：G2 正是产出 Development Set 的阶段，若要求包含"Development Set 冻结"的 relay-gate，会形成循环；ADR-001 第 6 条已经把真实 Pilot 与编排器解耦，G2 同理。

### B2. Pilot 只要求 relay-gate

Pilot 按 ADR-001 第 6 条，只要求 `relay-gate.json`（包含 Development Set 冻结），不要求 `G1_PASS`。

同 B1：每一次真实启动之前，都必须实时复核对应 provider 与共同门禁的当前证据、授权、TCB，以及适用产物（包括 Development Set 的实际字节哈希）的完整性；未获准的 provider 跳过并记为"未覆盖"，不信任已缓存的 PASS。

### B3. 接口文件格式

两份 relay 证据 `reports/supervisor-acceptance.json` 与 `reports/e01-verification.json` **都由 I02 写出**；I03 只负责编排器的 g1-gate。这样 relay-gate 不依赖 O08、I03 和编排器，保持 B1、B2 的解耦。两份文件均为：

```json
{"schema_version":"0.1","status":"PASS","tcb_digest":"<当前 TCB 摘要>"}
```

键集合严格相等，不允许多余或缺失的键。I02 必须按此格式写出。

### B4. deadlines.json

这是两件分开的事：

- **authorization.json**：宿主记录的原始输入字段 `deadlines_raw` 改名为 `provider_limits_raw`。
- **deadlines.json**：结构变为每个 provider 一条记录 `{authorization_window_end, provider_limit, effective}`；有效截止时间 `effective` = min(授权窗口, provider 使用限制)（与 ADR-001 第 4 条一致）。
- **与授权绑定**：时间参数必须与已批准的授权绑定——纳入 policy_hash，或在执行时与 authorization.json 逐项比对。
- **缺失与 null**：字段缺失与显式 null 要区分。`provider_limit` 显式为 null 表示该 provider 没有已知使用限制；**字段缺失一律 fail closed**。`authorization_window_end` 缺失或为 null 一律 fail closed。
- 在 `docs/spec/FROZEN.md` 中注明这一项已被 ADR-003 修订。

## 影响

- PR #50（O07）依赖本 ADR 的 A 节，必须在本 ADR 合并后再合并。
- PR #51（I01）已按 B 节实现并按审查意见修订；B3 的接口格式由 I02 承接。
- 第 C 节的 oracle 同步由单独的 tcb PR 完成，须在本 ADR 合并后再合并。
- 本 ADR 不修改基础规范文本，以保持哈希一致（见 `docs/spec/FROZEN.md`）。
