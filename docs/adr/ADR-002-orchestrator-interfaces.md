# ADR-002：编排器外部接口（supervisor collect、evaluator 契约、验收设施）

- 状态：提议（技术负责人起草，副负责人 ChatGPT 审查结论为 ACCEPT WITH AMENDMENTS，本文已纳入全部修订）；修订 2 纳入 Codex 对 PR #39 的审查（5 项 confirmed_defect、1 项 advisory）；修订 3 纳入 Codex 对修订 2 的复审（3 项 confirmed_defect）；修订 4 只改措辞、不改语义（A2 活动状态的定义、B4 与 §5.4 的对应关系、F 节补充验证记录字段的暴露方式）；待 koi 在 PR 中批准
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

**哈希字符串格式（全文统一）**：

- **字节哈希**（`collect.sha256`、`inspect.source_sha256`、`inspect.repacked_sha256`）一律是 64 位小写十六进制，**不带前缀**。
- **带前缀的哈希**（`canonical_hash`、§4.6 的 `artifact_hash`、B3 的 `review_artifact_hash` 和 `target_artifact_hash`）一律是 `"sha256:" + 64 位小写十六进制`。
- 两种格式之间只允许一种换算：`"sha256:" + <字节哈希>`。凡本文写"必须相等"的地方，都按这条换算后逐字节比较。其他格式（大写、空白、别的前缀）一律视为违反 schema。

**A2. supervisor 新增只读子命令 `halt-status`（修订 §6.3）**

```json
{"halt_marker": true, "active_units": [], "enumeration_ok": true}
```

- `halt_marker`：HALT 标记是否存在。
- `active_units`：当前仍处于活动状态的 `kb-attempt-*`、`kb-evalrun-*` 单元列表。"活动状态"包括 `active`、`activating`、`deactivating`、`reloading`。
- `enumeration_ok`：枚举单元的命令是否成功。为 `false` 时，`active_units` 不可信。
- **全局 HALT 已生效**，当且仅当 `halt_marker=true`、`enumeration_ok=true`、`active_units=[]` 三条同时成立。
- 这是只读查询，不写任何状态，不读取 Agent 内容。"只读"指不改变系统状态：fake supervisor 为了让验收可观察而记录 halt-status 调用（写调用记录），不违反"只读"（batch-2 补充，CC-005 裁定）。M2 只由 fake supervisor 实现；真实 supervisor 的实现归入 F01。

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

**B1 响应 schema（调用方逐项核验，任一不符即为接口错误）**：

- 上表 10 个字段**必须全部出现**，不允许缺键；出现未列出的字段也视为违反 schema。`null` 只允许出现在下面明确允许的位置，"缺失"与"`null`"不等价。
- `ok`：布尔值。`reasons`：字符串列表；`ok=true` 时必须为空，`ok=false` 时必须非空。
- `source_sha256`：始终为 64 位小写十六进制，不允许 `null`（evaluator 读不到文件属于接口错误，不是 `ok=false`）。
- `ok=true` 时，`canonical_hash`（`sha256:` + 64 位十六进制）、`repacked_path`（绝对路径）、`repacked_sha256`（64 位十六进制）都必须非 `null` 且格式正确；`ok=false` 时三者必须为 `null`，不返回任何可以晋升的产物。
- `claim_status` ∈ {`valid`, `absent`, `malformed`}（§4.4）；只有 `valid` 时 `claim` 为对象，否则为 `null`。
- `findings_status` ∈ {`valid`, `absent`, `malformed`}。
- `security_alerts`：**必须是列表**，`[]` 表示可信检查确实没有告警；字段缺失或不是列表都是接口错误，绝不能当作"无告警"。每项为 `{"kind": ..., "detail": ...}`，`kind` ∈ {`canary_hit`, `secret_fingerprint_hit`, `other`}。`security_alerts` 非空时 `ok` 必须为 `false`。

**安全告警与 HALT（§5.6、§5.9）**：

- §5.9 的 HALT 包含两件事：拒绝新的启动，以及停止所有活动单元。只写标记只做到了前一件。
- 按 §5.9，只有可信组件才能发起 HALT。`kind` 为 `canary_hit` 或 `secret_fingerprint_hit` 时，**可信 evaluator 必须在返回响应之前发起完整的 HALT**，即执行等同于 `kb-supervisor halt` 的操作（写入标记并两段式停止全部单元，见 S05）。evaluator 怎样经由固定的特权入口调用 supervisor 的 halt，属于真实集成，归入 F01。编排器绝不发起 HALT。
- 编排器收到这两类告警后：立即停止启动新的 attempt，不晋升该产物，job 进入 `quarantined`，然后在有限时间内（上限写入配置）轮询 `KB_SUPERVISOR halt-status`（A2），直到"全局 HALT 已生效"。
- 超时仍未生效，属于安全事件：编排器停止一切新的启动和调度，以非零退出码结束，并在报告中标为 `halt_unconfirmed`。它不会自行尝试停止单元，因为这需要特权。
- fake evaluator 与 fake supervisor 在 fake 世界中模拟"发起完整 HALT"和"halt-status"；真实实现归入 F01。
- **CAS 对象的复核也通过 `inspect` 完成**：对 CAS 对象再执行一次 `inspect`，比较 `canonical_hash`。O04 不得另写一套归档解析逻辑。

**B2. `verify <artifact_path> <evaluator_id> <attempt_id>`**

- `artifact_path` 必须是 `inspect` 返回的 `repacked_path` 或 CAS 对象。
- 返回完整的 §4.6 验证记录，其中 `artifact_hash` 等于该产物的 `canonical_hash`。§4.6 的字段必须全部出现，不允许未知字段。

**一致性规则**（违反任一条即为接口错误）：

- `attempt_id` 与本次请求一致；`evaluator_id` 与本 job 一致；`artifact_hash` 与被验证产物的 `canonical_hash` 一致；
- `status` ∈ {`pass`, `fail`, `invalid`, `infra_error`, `timeout`}；`checks_total`、`checks_passed` 为非负整数（不能是 bool），且 `0 <= checks_passed <= checks_total`；
- `status=pass` ⇒ `checks_total > 0` 且 `checks_passed == checks_total`。本接口没有"可选检查"，这条就是"全部必需检查通过"的机械条件。它是**单向**的：`checks_passed == checks_total` 不能推出 `pass`。例如现有 judge-driver 在输出多出额外项时，会返回 `fail` 且 `checks_passed == checks_total`，这是合法的；
- `status=fail` ⇒ `checks_total > 0`；
- `status` ∈ {`timeout`, `infra_error`} ⇒ `checks_total > 0`（填写计划执行的检查数）；
- `checks_total == 0` ⇒ `status=invalid`（§4.6 原文）。零检查项的 `invalid` 是**合法业务结论**，不是接口错误。

**业务结论的映射**（退出码 0、通过上述核验之后）：

| `status` | 处理 |
|---|---|
| `pass` | 满足 §5.6 其余条件时，可成为 `accepted_artifact` |
| `fail` | `failure_category=task_failure` |
| `invalid` | `failure_category=invalid_output` |
| `timeout` | `failure_category=timeout`（被测代码在可信沙箱内超时，属于被评任务的结果） |
| `infra_error` | `failure_category=infra_crash` |

这些都按 §5.4 各模式的规则处理（重试、记录、不计成绩）。只有违反 schema 或一致性规则、以及 B4 列出的情况，才是接口错误。

其他 attempt 的 PASS 不得复用。真实 evaluator 只接受预先注册的 `evaluator_id`，绝不能把它解释为命令或脚本路径。

**B3. `confirm-findings <review_artifact_path> <target_artifact_path>`**

```json
{"review_artifact_hash": "sha256:...", "target_artifact_hash": "sha256:...",
 "confirmed": [{"id": "F-001", "violations": ["O1"], "evidence_refs": []}],
 "advisory": [], "disputed": [], "security_disposition": "clear", "security_alerts": []}
```

**参数与哈希口径（审查证据绑定）**：

- `.kb/findings.json` 只存在于原始归档中，规范化归档会剥离 `.kb/`（§4.7、§5.6）。因此 `review_artifact_path` **必须是审查 attempt 的原始归档**：即 `collect` 返回、且已经过 `inspect`（`ok=true`）的那一份。编排器只按字节保存它（`evidence/raw/sha256/<ab>/<hex>`），只做字节复制和字节 SHA-256，不解析内容。
- `target_artifact_path` **必须是被审查产物的 CAS 对象**。
- `review_artifact_hash` = `"sha256:"` + 原始审查归档的字节 SHA-256。核对规则：`review_artifact_hash == "sha256:" + collect.sha256`，并且 `collect.sha256 == inspect.source_sha256`（后两者都是无前缀的字节哈希，见 A 的格式规则）。
- `target_artifact_hash` = 被审查产物的规范化哈希（§4.7），必须等于该产物在 CAS 中的键。
- 调用方在采信 `confirmed`、`advisory`、`disputed` 或 `security_disposition` 之前，必须同时核对这两个哈希；任一不符即为接口错误，不得采信任何内容。

**响应 schema**：所有字段必须出现；`confirmed`、`advisory`、`disputed`、`security_alerts` 必须是列表；`confirmed` 每项必须含 `id`、非空 `violations`、`evidence_refs`。`security_alerts` 的规则与 B1 相同（包括 HALT 的处理）；`security_alerts` 非空时 `security_disposition` 必须为 `quarantined`。`advisory` 与 `disputed` 的每个条目结构为 `{"id": 非空字符串, "note": 字符串}`，不允许其他字段（batch-2 补充，CC-005 裁定）。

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
- 以下情况都属于接口或基础设施错误：非零退出码、超时、没有输出、JSON 畸形（包括重复键、NaN、Infinity）、违反 B1–B3 的 schema 或一致性规则、哈希绑定不符。
- 这些错误**全部**映射为 `failure_category=unclassified`，包括 evaluator 调用本身超时。调用超时是接口故障，不能映射为业务的 `timeout`：后者在评测模式下会记为成绩，前者只能记为基础设施事件、不计成绩（§5.4 中两类分属不同行：业务 `timeout` 计成绩，`unclassified` 不计成绩）。**不新增**状态枚举。B2 的业务结论映射见上表，与接口错误互不混用。
- `infra_crash` 已在 §5.4 中列出，但 rc5 的 `kb_evaltool.FAILURE_CATEGORIES`（oracle O7 的枚举）漏收了它。该同步归入 O03 的验收设施 PR（见 F），不再归 B03。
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

**一票两 PR 的例外**：O03 分两个 PR 提交，PR① 为本节的验收设施更新（tcb），PR② 为 fake 组件。两者都以 `[O03]` 开头、正文写 `Refs #<O03>`，由 PR② 关票。这是贡献规范 §1"一票一 PR"的显式例外，只适用于 O03。

1. §6.1：新增环境变量 `KB_EVALUATOR`。
2. §6.5：场景对象新增 `fake_evaluator` 字段，与 `fake_supervisor` 一样限制在 64 KB 以内。
3. `kb_evaltool` 的场景 schema 校验和 `scenario-pack`：接受并打包 `fake_evaluator`，打包 `suite/fake-evaluator/`。
4. `kb_scenario_exec`：注入 `KB_EVALUATOR`（指向 `suite/fake-evaluator/fake_evaluator.py`）和 `KB_FAKE_EVAL_SCRIPT`，删除 `KB_MOCK_AGENT_DIR`。
5. oracle 不得采信 fake evaluator 的判定，它仍然只依据契约层面的证据（status、CAS、验证记录）作出判断。
6. `kb_evaltool.FAILURE_CATEGORIES`（oracle O7 的枚举）补入 `infra_crash`，与 §5.4 一致。
7. oracle O3 加强：每个晋升对应的 pass 验证记录，其 `artifact_hash` 必须等于晋升对象的规范化哈希，`evaluator_id` 必须是该 job 注册的 evaluator，且 `checks_total > 0`、`checks_passed == checks_total`。只按 `attempt_id` 匹配 PASS 不够。
8. 验收：对生成的场景包列出成员，确认 `suite/fake-evaluator/fake_evaluator.py` 确实被打包且其 SHA-256 与仓库文件一致；执行器从包内路径加载。
9. 验收所需的验证记录字段（`artifact_hash`、`evaluator_id`、`checks_total`、`checks_passed`）通过编排器的 `status --json` 的 `verifications` 暴露。这是对 §6.2 最小字段的扩充，仅用于离线验收。

### 必须补充的回归场景（写入 O07，共 14 个）

- `collect` 与 `inspect` 的哈希不一致；
- `inspect` 通过，但没有返回规范化产物；
- evaluator 返回了错误的 `attempt_id`；
- evaluator 返回零检查项的 PASS；
- evaluator 调用失败，或输出非法；
- `security_disposition` 为 `quarantined`；
- 不可信的审查声明试图触发全局 HALT；
- 同一份原始产物被反复处理时，结果幂等；
- 零检查项的 `invalid` 被当作业务结论处理（记 `invalid_output`），而不是接口错误；
- `inspect` 返回 `ok=true` 但缺少字段，或 `security_alerts` 缺失；
- `confirm-findings` 返回的 `review_artifact_hash` 或 `target_artifact_hash` 与调用方记录不符；
- 可信告警 `canary_hit` 出现，但 `halt-status` 在时限内未显示全局 HALT 已生效；
- evaluator 调用超时被记为 `unclassified`，而不是业务 `timeout`；
- `verify` 返回 `fail` 且 `checks_passed == checks_total`（合法），以及 `pass` 且 `checks_passed < checks_total`（接口错误）。

## 规范优先级

ADR-002 > ADR-001 > 基础规范文本（rc5）。基础文本不改动，以保持哈希一致。

## 派发

| 范围 | 时机 |
|---|---|
| S01–S05、B01、O01 | 不受影响，照常进行 |
| O02–O08 | 等本 ADR 合入后派发 |
