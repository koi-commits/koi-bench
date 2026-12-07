# ADR-002：编排器外部接口（supervisor collect、evaluator 契约、验收设施）

- 状态：提议（技术负责人起草，副负责人 ChatGPT 审查结论为 ACCEPT WITH AMENDMENTS，本文已纳入全部修订）；待 koi 在 PR 中批准
- 决策人：koi；起草：Claude；审查：ChatGPT
- 日期：2026-12-08
- 范围：只补齐接口契约，不改变总体架构、威胁模型和既有安全门禁。本文批准的是接口设计，不代表代码已验收，也不授权真实账户接入或无人值守执行。

## 背景

在派发 M2 之前核对冻结规范，发现三处接口缺口：

1. **拿不到产物。** §6.3 的 `collect` 只返回 `{status, bytes, sha256, rejected_count}`，不说明产物在哪里。非 root 编排器因此无法获取产物。
2. **验证没有可信接口。** 编排器的 verify 阶段没有可信判定接口，claim 由谁解析也没有规定。按 R-1，不可信内容只能由可信组件解析。
3. **审查确认没有接口。** 审查阶段确认缺陷（§4.5）时调用什么接口，没有定义。

## 决策

### A. supervisor 的 `collect`（修订 §6.3）

`collect` 的输出增加字段 `artifact_path`，规则如下：

- `status=ok` 时，`artifact_path` 是调用方可读的绝对路径；其他状态下为 `null`。
- 路径由 supervisor 生成，绝不能来自 Agent 的自我声明。
- 同一个 attempt 重复采集成功时，返回的路径必须指向内容相同的快照。
- `sha256` 指原始归档文件的字节级 SHA-256，**不是**规范化产物哈希。
- 编排器不能因为路径存在或 `collect` 成功，就认定产物可以接受。`rejected_count != 0` 时，仍然禁止晋升。

M2 阶段只由 fake supervisor 实现这些规则，不修改现有的特权 supervisor。真实 supervisor 的只读交接、路径限制、快照不可变性和访问权限，归入 F01。

### B. evaluator 契约（新增 §6.6）

环境变量 `KB_EVALUATOR` 指向一个可执行程序。它的每个子命令都只输出一个 JSON 对象。

**B1. `inspect <artifact_path>`**

```json
{"ok": true, "reasons": [], "source_sha256": "...", "canonical_hash": "sha256:...",
 "repacked_path": "/abs/path/artifact.tar", "repacked_sha256": "...",
 "claim_status": "valid", "claim": {}, "findings_status": "absent", "security_alerts": []}
```

| 字段 | 含义 |
|---|---|
| `source_sha256` | 原始归档的字节哈希，必须与 `collect.sha256` 一致，以此把二者绑定起来 |
| `canonical_hash` | 规范化内容哈希（§4.7），用作 CAS 的键 |
| `repacked_path` | 由可信组件按 §5.6 规范化重新打包后的归档 |
| `repacked_sha256` | 重新打包后归档的字节哈希，用于核验完整性 |
| `claim` | 照搬 Agent 的声明。它仍是不可信的自我陈述，不具有任何授权效力 |
| `security_alerts` | 只能由可信检查生成 |

补充规则：

- `ok=false` 时，`canonical_hash`、`repacked_path`、`repacked_sha256` 必须为 `null`，不返回任何可以晋升的产物。
- 字段无效或缺失时，按 schema 填 `null`，调用方不得自行猜测。
- **CAS 对象的复核也通过 `inspect` 完成**：对 CAS 对象再执行一次 `inspect`，比较 `canonical_hash`。O04 不得另写一套归档解析逻辑。

**B2. `verify <artifact_path> <evaluator_id> <attempt_id>`**

- `artifact_path` 必须是 `inspect` 返回的 `repacked_path` 或 CAS 对象。
- 返回完整的 §4.6 验证记录，其中 `artifact_hash` 等于该产物的 `canonical_hash`。

调用方必须逐项核验：

- `attempt_id` 与本次请求一致；
- `evaluator_id` 与本 job 一致；
- `artifact_hash` 与被验证的产物一致；
- `checks_total > 0`；
- `checks_passed <= checks_total`；
- `pass` 必须意味着全部必需检查都通过。

任何一项不满足，按接口错误处理。其他 attempt 的 PASS 不得复用。真实 evaluator 只接受预先注册的 `evaluator_id`，绝不能把它解释为命令或脚本路径。

**B3. `confirm-findings <review_artifact_path> <target_artifact_path>`**

```json
{"review_artifact_hash": "sha256:...", "target_artifact_hash": "sha256:...",
 "confirmed": [{"id": "F-001", "violations": ["O1"], "evidence_refs": []}],
 "advisory": [], "disputed": [], "security_disposition": "clear", "security_alerts": []}
```

`security_disposition` 的取值：

- `clear`：不存在需要继续隔离的安全事项；
- `quarantined`：存在尚未排除的安全风险，job 应进入 `quarantined`。

以下语义保持不变：

- 只有 `confirmed` 中的条目才会进入修复循环；
- `advisory` 不阻塞流程；
- `disputed` 必须保留在报告里，不能当作已通过；
- 确认一条缺陷，仍须满足 §4.5 的全部条件：引用规范、提供合法场景、由外部 oracle 判定、两次独立运行结果一致；
- 可信监测确认的边界失效，按原规范触发 HALT，不能由 Agent 的 `claimed_category` 决定。

**B4. 退出码**

- 退出码 0 表示接口调用成功，业务结论看 JSON。例如 `verify` 返回 `status=fail`、`inspect` 返回 `ok=false`，退出码都是 0。
- 以下情况都属于接口或基础设施错误：非零退出码、超时、没有输出、JSON 畸形、违反 schema。
- 这些错误按 §5.4 已有的 `failure_category` 映射（`unclassified`、`infra_crash` 等），**不新增**状态枚举。
- 任何接口异常都不得被当作 PASS。

### C. fake evaluator 由验收方实现

fake evaluator 由验收方 Claude Code 在 O03 中实现，要求如下：

- 只依据本 ADR 的契约编写，不读取编排器实现来决定预期行为；
- 由场景确定性驱动；
- 能模拟以下情况：成功、验证失败、非法产物、畸形响应、超时、确认缺陷、安全隔离；
- 保留调用记录，供验收检查使用。

fake evaluator **不是**可信裁判，G1 的最终判定仍由外部的 `scenario-judge` 和 oracle 作出。真实 evaluator（kb-evaltool 适配层）归入 F01。

### D. 编排器的外部交互边界

凡是涉及 Agent 执行、产物语义解析、可信验证、审查缺陷确认的操作，编排器只能通过 `KB_SUPERVISOR` 和 `KB_EVALUATOR` 这两个受控接口进行。

| 编排器**可以** | 编排器**禁止** |
|---|---|
| 读写自身授权目录内的 SQLite | 直接调用真实 Agent CLI |
| 维护 CAS、事件记录和状态文件 | 自行解析不可信归档，或其中的 claim、findings |
| 计算普通的字节级 SHA-256 | 自行执行被测代码 |
| 执行本地原子文件操作 | 自行生成可信的 PASS 判定 |
| 处理 STOP、HALT 和截止时间 | 绕过 supervisor 执行特权操作 |
| 读取合法配置和接口响应 | |

### E. O03 的范围

O03 改为：fake supervisor、fake evaluator、null-stub。

- fake 世界里的产物由 fake supervisor 按场景直接合成；
- mock agent 只保留给 F01 的真实集成使用。

### F. 验收设施同步修改（由验收方以独立的 PR 提交，标签 `tcb`，须经跨家族审查）

1. §6.1：新增环境变量 `KB_EVALUATOR`。
2. §6.5：场景对象新增 `fake_evaluator` 字段，与 `fake_supervisor` 一样限制在 64 KB 以内。
3. `kb_evaltool` 的场景 schema 校验和 `scenario-pack`：接受并打包 `fake_evaluator`，打包 `suite/fake-evaluator/`。
4. `kb_scenario_exec`：注入 `KB_EVALUATOR`（指向 `suite/fake-evaluator/fake_evaluator.py`）和 `KB_FAKE_EVAL_SCRIPT`，删除 `KB_MOCK_AGENT_DIR`。
5. oracle 不得采信 fake evaluator 的判定，它仍然只依据契约层面的证据（status、CAS）作出判断。

### 必须补充的回归场景（写入 O07）

- `collect` 与 `inspect` 的哈希不一致；
- `inspect` 通过，但没有返回规范化产物；
- evaluator 返回了错误的 `attempt_id`；
- evaluator 返回零检查项的 PASS；
- evaluator 调用失败，或输出非法；
- `security_disposition` 为 `quarantined`；
- 不可信的审查声明试图触发全局 HALT；
- 同一份原始产物被反复处理时，结果幂等。

## 规范优先级

ADR-002 > ADR-001 > 基础规范文本（rc5）。基础文本不改动，以保持哈希一致。

## 派发

| 范围 | 时机 |
|---|---|
| S01–S05、B01、O01 | 不受影响，照常进行 |
| O02–O08 | 等本 ADR 合入后派发 |
