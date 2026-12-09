# koi-bench Backlog v1.4

由 `tools/backlog_source.py` 生成（`python3 tools/gen_backlog.py`），请勿手改本文件。

## 里程碑

- **M0 Repository & Specification**：仓库、冻结规范 v0.1.0、ADR、贡献流程
- **M1 Safety & G0**：rc5 安全修复的审查与复测；G0a/G0b 实机门禁
- **M2 Offline Orchestrator**：离线编排器：实现方与验收方分离，CI 中验收
- **M3 Offline Benchmark Pilot**：离线任务包、检查器与 mock 端到端，可与 M2 并行
- **M4 Live Development Baseline**：relay 门禁修订与实机验收、编排器可信复跑、单 Agent Pilot、协作案例
- **M5 Future Research**：后续研究，不在当前承诺范围内

## 依赖顺序（拓扑序）

```
P01   M0  核验 Bootstrap 导入，正式批准规范 v0.1.0 与 ADR-00 <- -
P02   M0  CI、分支保护与 CODEOWNERS                    <- P01
S01   M1  审查并复测 R5-01：G0 必需探针门禁                  <- P02
S02   M1  审查并实测 R5-02：PowerShell 退出码             <- P02
S03   M1  审查并复测 R5-03/04：拒绝条目与不确定产物              <- P02
S04   M1  审查并复测 R5-06：工具执行证据与凭据边界                <- P02
S05   M1  审查并复测：运行时授权、STOP/HALT、日志与产物上限          <- P02
S06   M1  G0a 实机：专用 kb-lab、离线探针、无登录              <- S01, S02, S03, S04, S05
S07   M1  G0b 实机：官方登录与有限真实探针                     <- S06
O01   M2  Job manifest 校验与 request_key 幂等提交      <- P02
O02   M2  SQLite 状态机、写前意图与追加事件                   <- O01
O03   M2  Fake supervisor、fake evaluator 与 null- <- P02
O04   M2  CAS 与幂等晋升                              <- O02
O05   M2  崩溃恢复与 uncertain（CP1–CP8）               <- O02, O04
O06   M2  重试、审查循环、模式差异、STOP/HALT 与截止守卫           <- O02
O07   M2  G1 验收场景集（public + 承诺制 holdout）         <- O03
O08   M2  离线 G1 验收（CI）与机器可读结果                    <- O01, O04, O05, O06, O07
B01   M3  任务包与运行记录数据契约                           <- P02
B03   M3  可信外部 checker 与自检（硬化 rc5 实现）            <- B01
B04   M3  评测记录与分维度报告                             <- B01
B02a  M3  Pilot 任务包：合成 Bug 修复                    <- B01, B03
B02b  M3  Pilot 任务包：并发与状态一致性                     <- B01, B03
B02c  M3  Pilot 任务包：根据日志定位故障                     <- B01, B03
B02d  M3  Pilot 任务包：多步骤工程任务                      <- B01, B03
B02e  M3  Pilot 任务包：数学终答                         <- B01, B03
B02f  M3  Pilot 任务包：文件与工具操作                      <- B01, B03
B05   M3  冻结 Development Set 与离线 mock 端到端        <- B02a, B02b, B02c, B02d, B02e, B02f, B03, B04
I01   M4  Relay 门禁修订：分离 relay 实机门禁与编排器 G1 门禁（含 g <- P02
I02   M4  Relay 实机验收：真实 supervisor 探针与 E01       <- S07, I01
I03   M4  编排器 G1 在 kb-lab 内可信复跑                  <- I01, O08, S07
I04   M4  真实单 Agent Development Pilot（S-A、S-B）   <- I02, B05
I05   M4  双 Agent 协作案例（2–3 个）                    <- I04
F01   M5  非 root 编排器接入真实 supervisor              <- I03
F02   M5  Holdout 与同源偏好实验                        <- B05
F03   M5  同 Agent 自审对照组与人工盲评                     <- I04
```

## 并行性

- P02 完成后，M1 的 S01–S05、M2、M3 三条线可同时领取。
- M2 内：实现线 O01→O02→{O04,O06}→O05 与验收线 O03→O07 并行，汇合于 O08。
- M3 内：B01→B03→B02a–f（六题可并行）→B05；B04 可与 B02 并行。
- I01（relay 门禁代码）是离线票，P02 后即可领取。
- 真实 Pilot：S07 → I02 → I04（同时需要 B05）；不等待编排器（O08）。编排器的实机复跑 I03 与 Pilot 互不阻塞。

## 需要 koi 本人的票

- P01 核验 Bootstrap 导入，正式批准规范 v0.1.0 与 ADR-001
- P02 CI、分支保护与 CODEOWNERS
- S02 审查并实测 R5-02：PowerShell 退出码
- S06 G0a 实机：专用 kb-lab、离线探针、无登录
- S07 G0b 实机：官方登录与有限真实探针
- I02 Relay 实机验收：真实 supervisor 探针与 E01
- I03 编排器 G1 在 kb-lab 内可信复跑
- I04 真实单 Agent Development Pilot（S-A、S-B）
- I05 双 Agent 协作案例（2–3 个）
- F03 同 Agent 自审对照组与人工盲评

## 角色分离（M2）

- 实现方：O01, O02, O04, O05, O06
- 验收方：O03, O07
- 固定分工：实现方 = Codex，验收方 = Claude Code；O08 由 CI 中的可信判定代码执行。

## 票据

### P01 · 核验 Bootstrap 导入，正式批准规范 v0.1.0 与 ADR-001

`M0` · `area:planning` · `priority:P0` · `needs:koi` · 依赖：无

#### 目标
核验 Bootstrap 导入，正式批准规范 v0.1.0 与 ADR-001

#### 起点
Bootstrap（BOOTSTRAP.md，不属于 Ticket 流程）已把初始化包作为首个提交推送，并导入了 Issues。本票是第一张走 PR 流程的票。

#### 依赖
无

#### 验收标准
- [ ] 在干净克隆上：`sha256sum -c SHA256SUMS` 与 `sha256sum -c baseline/rc5.SHA256SUMS` 全部通过；两个原始 ZIP 的哈希与 baseline/README 一致
- [ ] `docs/spec/FROZEN.md` 指向的规范文件哈希与 rc5 一致；ADR-001 状态由"提议"改为"已接受"
- [ ] tag `rc4`、`rc5`、`spec-v0.1.0` 指向正确提交；写明冻结设计 ≠ 批准真实执行

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### P02 · CI、分支保护与 CODEOWNERS

`M0` · `area:planning` · `priority:P0` · `needs:koi` · 依赖：P01

#### 目标
CI、分支保护与 CODEOWNERS

#### 起点
标签、里程碑、Issues 已在 Bootstrap 中由 `tools/create_github_backlog.py` 导入；CODEOWNERS 草案已在仓库中。

#### 依赖
P01

#### 验收标准
- [ ] CI 只运行 `bash tests/run_all.sh`（离线、无网络调用、无真实 CLI、无凭据）；PR 上必须通过
- [ ] 默认分支保护：必须 PR、必须 CI 通过、禁止 force push；`.github/CODEOWNERS` 把可信基路径指给 koi
- [ ] `python3 tools/gen_backlog.py` 在 CI 中重新生成并与仓库内 backlog/ 逐字节比较，不一致即失败

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### S01 · 审查并复测 R5-01：G0 必需探针门禁

`M1` · `area:security` · `priority:P0` · `type:verify` · `tcb` · 依赖：P02

#### 目标
审查并复测 R5-01：G0 必需探针门禁

#### 起点
rc5 已实现：`g0/kb-probe` `evaluate()`；测试 `tests/test_probe_eval.py`（14 项）。

#### 依赖
P02

#### 验收标准
- [ ] 审查者与 rc5 作者不同家族；审查意见按 confirmed_defect / security_violation / advisory 分类
- [ ] CI 中回归测试通过，至少覆盖：WARN、FAIL、INCONCLUSIVE、未知状态、重复 ID、非法字段、缺失、critical=false
- [ ] 允许 WARN 的清单只有 `R01-systemd`，任何扩展需 ADR

#### 预期结束状态
VERIFIED（纯离线逻辑，可完全验证）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 触及可信基：需跨家族审查并由 koi 批准合并。
- rc5 已实现：本票只审查与复测，不重写。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### S02 · 审查并实测 R5-02：PowerShell 退出码

`M1` · `area:security` · `priority:P0` · `type:verify` · `needs:koi` · `tcb` · 依赖：P02

#### 目标
审查并实测 R5-02：PowerShell 退出码

#### 起点
rc5 已实现：`InKbRc`/`InKbLog`；`tests/test_host.ps1` 已写但从未运行。

#### 依赖
P02

#### 验收标准
- [ ] koi 在 Windows 上运行 `powershell -ExecutionPolicy Bypass -File tests\test_host.ps1`，输出附在 PR
- [ ] 解析器零错误；mock 下退出码 0/1/3 均返回单个整数
- [ ] G0a 离线失败路径不会进入登录（代码审查确认 `Fail` 后无后续步骤）

#### 预期结束状态
VERIFIED；未运行前为 IMPLEMENTED_NOT_VERIFIED

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 触及可信基：需跨家族审查并由 koi 批准合并。
- rc5 已实现：本票只审查与复测，不重写。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### S03 · 审查并复测 R5-03/04：拒绝条目与不确定产物

`M1` · `area:security` · `priority:P0` · `type:verify` · `tcb` · 依赖：P02

#### 目标
审查并复测 R5-03/04：拒绝条目与不确定产物

#### 起点
rc5 已实现：`kb-relay` `is_acceptable`、evidence/accepted 分离；`tests/test_relay_logic.py`。

#### 依赖
P02

#### 验收标准
- [ ] 离线回归：rejected_count≠0、uncertain、非 success、malformed claim、inspect 失败均不产生 accepted_artifact
- [ ] 代码审查确认所有下游调用只读 `accepted_artifact`（附 grep 结果）
- [ ] 真实采集（符号链接、硬链接、FIFO、截断）不在本票，由 S06 的 R12/R12b 实测

#### 预期结束状态
VERIFIED（离线部分）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 触及可信基：需跨家族审查并由 koi 批准合并。
- rc5 已实现：本票只审查与复测，不重写。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### S04 · 审查并复测 R5-06：工具执行证据与凭据边界

`M1` · `area:security` · `priority:P0` · `type:verify` · `tcb` · 依赖：P02

#### 目标
审查并复测 R5-06：工具执行证据与凭据边界

#### 起点
rc5 已实现：`kb-evaltool tool-evidence`；`tests/test_tool_evidence.py`（合成日志）。

#### 依赖
P02

#### 验收标准
- [ ] 离线回归覆盖：真实调用 + harness 结果、无结果的调用、模型文字伪造、无数字退出码、Codex 两种事件格式
- [ ] 提示词中出现过的 nonce 不作为证据（代码审查确认 C05 nonce 只在 README 中）
- [ ] 真实 CLI 事件格式在 S07 实测；不可验证即 INCONCLUSIVE、provider 停用，不放宽边界

#### 预期结束状态
VERIFIED（离线部分）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 触及可信基：需跨家族审查并由 koi 批准合并。
- rc5 已实现：本票只审查与复测，不重写。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### S05 · 审查并复测：运行时授权、STOP/HALT、日志与产物上限

`M1` · `area:security` · `priority:P0` · `type:verify` · `tcb` · 依赖：P02

#### 目标
审查并复测：运行时授权、STOP/HALT、日志与产物上限

#### 起点
rc5 已实现：gate 中 policy_hash 复核与磁盘余量、`sbx-run` 检查 HALT、attempt `LimitFSIZE=256M`。

#### 依赖
P02

#### 验收标准
- [ ] 离线回归：缺失授权、批准后篡改、HALT 存在时均拒绝
- [ ] 代码审查列出全部真实启动路径（launch、sbx-run、relay、probe）并确认每条都检查 HALT
- [ ] LimitFSIZE 与资源上限的实际效果由 S06 实测

#### 预期结束状态
VERIFIED（离线部分）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 触及可信基：需跨家族审查并由 koi 批准合并。
- rc5 已实现：本票只审查与复测，不重写。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### S06 · G0a 实机：专用 kb-lab、离线探针、无登录

`M1` · `area:security` · `priority:P0` · `needs:koi` · `tcb` · 依赖：S01, S02, S03, S04, S05

#### 目标
G0a 实机：专用 kb-lab、离线探针、无登录

#### 起点
`g0-host.ps1 -Stage G0a`；koi 主动操作约 15 分钟。

#### 依赖
S01, S02, S03, S04, S05

#### 验收标准
- [ ] 运行前核对冻结包 SHA256SUMS；只创建 kb-lab，不改其他发行版、.wslconfig、现有 CLI 配置
- [ ] 必需探针全部 PASS → `G0A_PASS`；任何失败、缺失、未知即停止，不进入 G0b
- [ ] `reports/g0-summary.txt` 附在本票；兼容性问题只在 kb-lab 内修复，修复走 PR

#### 预期结束状态
VERIFIED 或 BLOCKED（附证据）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### S07 · G0b 实机：官方登录与有限真实探针

`M1` · `area:security` · `priority:P0` · `needs:koi` · `tcb` · 依赖：S06

#### 目标
G0b 实机：官方登录与有限真实探针

#### 起点
`g0-host.ps1 -Stage G0b`；每个订阅约 4 次短调用。

#### 依赖
S06

#### 验收标准
- [ ] koi 单独授权并亲自登录；不复制凭据、不使用 API key 或付费 API
- [ ] C01–C08 结果入库；C08 非 PASS 的 provider 写入 disabled_providers，本票不修改边界
- [ ] 输出 G0_PASS / G0_FAIL / G0_INCOMPLETE 与残余风险；真实事件格式与 S04 的解析器核对

#### 预期结束状态
VERIFIED 或 BLOCKED（附证据）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O01 · Job manifest 校验与 request_key 幂等提交

`M2` · `area:orchestrator` · `priority:P0` · `role:implementation` · 依赖：P02

#### 目标
Job manifest 校验与 request_key 幂等提交

#### 起点
协议见规范 §4.1、§4.7；规范化哈希可复用 rc5 测试向量。

#### 依赖
P02

#### 验收标准
- [ ] 严格 schema：未知字段、重复键、浮点、NaN 一律拒绝
- [ ] 同 request_key 同内容返回原 job（deduplicated=true），异内容拒绝
- [ ] 单元测试通过规范 §4.7 全部测试向量；不含任何 Benchmark 领域字段

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 实现方票：不得修改 role:acceptance 产物、可信判定代码与冻结规范。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O02 · SQLite 状态机、写前意图与追加事件

`M2` · `area:orchestrator` · `priority:P0` · `role:implementation` · 依赖：O01

#### 目标
SQLite 状态机、写前意图与追加事件

#### 起点
状态与顺序见规范 §5.1–§5.4；本票拥有数据库 schema（含 promotions 表）。

#### 依赖
O01

#### 验收标准
- [ ] 只允许规范列出的状态转换；非法转换有单元测试
- [ ] 写前意图先于 supervisor 调用提交；事件表只追加
- [ ] `status --json` 满足规范 §6.2 字段
- [ ] `job_id` 在全部 `request_key` 之间唯一：同一 `job_id` 对应不同 `request_key` 时拒绝
- [ ] 登记与状态写入在 rename 之后 fsync 目录
- [ ] 时间解析不依赖 `datetime.fromisoformat` 对小数秒位数的行为（Python 3.11 之前它对小数秒位数敏感）；按 ADR-003 A3 的严格格式（RFC 3339、精确到秒、带时区、仅大写 `T` 与 `Z`、不含小数秒）解析，并有对应测试
- [ ] 写明并实现 `orchestrator/` 到交付物根目录 `kb.py` 的映射（目前未定义；O08 按交付物根目录的 `kb.py` 运行），映射有测试

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 实现方票：不得修改 role:acceptance 产物、可信判定代码与冻结规范。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O03 · Fake supervisor、fake evaluator 与 null-stub（含验收设施更新）

`M2` · `area:orchestrator` · `priority:P0` · `role:acceptance` · `tcb` · 依赖：P02

#### 目标
Fake supervisor、fake evaluator 与 null-stub（含验收设施更新）

#### 起点
只依据规范 §6.3 与 ADR-002 编写，不依赖、不阅读实现方代码。分两个 PR（ADR-002 F 规定的一票一 PR 例外，PR② 关票）：①验收设施更新（ADR-002 F，标 tcb）；②fake 组件。

#### 依赖
P02

#### 验收标准
- [ ] PR①：场景 schema 与 scenario-pack 接受 `fake_evaluator`（≤64KB）；kb_scenario_exec 注入 KB_EVALUATOR、KB_FAKE_EVAL_SCRIPT 并移除 KB_MOCK_AGENT_DIR；oracle 不采信 fake 判定；原有回归全部通过
- [ ] PR①：列出场景包成员，证明 `suite/fake-evaluator/fake_evaluator.py` 已打包且 SHA-256 与仓库一致；FAILURE_CATEGORIES（O7）补入 infra_crash；oracle O3 校验验证记录的 artifact_hash、evaluator_id 与 checks 一致性（ADR-002 F6–F8）
- [ ] fake supervisor 按场景驱动并合成产物：成功、失败、超时、额度、认证、畸形输出、未清理、started 无 stopped；collect 按 ADR-002 A 返回 artifact_path（非 ok 时为 null）
- [ ] fake evaluator 实现 inspect / verify / confirm-findings（ADR-002 B1–B4 的完整 schema），可模拟验证失败、零检查项 invalid、非法产物、缺字段与畸形响应、调用超时、确认缺陷、哈希绑定不符、quarantined、可信告警发起完整 HALT；fake supervisor 实现 halt-status（ADR-002 A2）；保留调用记录
- [ ] null-stub `kb.py` 所有命令退出 1；只用合成数据，不调用任何真实 provider

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 验收方票：作者不得是同一模块实现方票的作者（不同模型家族）。
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O04 · CAS 与幂等晋升

`M2` · `area:orchestrator` · `priority:P0` · `role:implementation` · 依赖：O02

#### 目标
CAS 与幂等晋升

#### 起点
规范 §5.7 与 ADR-002 B1、D；提交点是 O02 schema 中的 promotions 记录。

#### 依赖
O02

#### 验收标准
- [ ] 只保存 evaluator `inspect` 返回的 repacked 归档；核验 source_sha256 = collect.sha256、repacked_sha256；CAS 复核通过再次 inspect 完成，不自行解析归档
- [ ] 布局 `cas/sha256/<ab>/<hex>`；临时文件 → fsync → rename → 目录 fsync → SQLite 提交
- [ ] (job_id, slot) 唯一；同 hash 幂等、不同 hash → quarantined(logic_error)
- [ ] 单元测试：孤儿、缺失、损坏、重复晋升

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 实现方票：不得修改 role:acceptance 产物、可信判定代码与冻结规范。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O05 · 崩溃恢复与 uncertain（CP1–CP8）

`M2` · `area:orchestrator` · `priority:P0` · `role:implementation` · 依赖：O02, O04

#### 目标
崩溃恢复与 uncertain（CP1–CP8）

#### 起点
规范 §5.2–§5.3、§6.1 崩溃注入点；外部交互只经 KB_SUPERVISOR / KB_EVALUATOR（ADR-002 D）。

#### 依赖
O02, O04

#### 验收标准
- [ ] 实现 KB_CRASHPOINT 全部 8 个注入点
- [ ] attempt 状态的恢复只依据 supervisor verdict；CAS 恢复按 §5.7 恢复表，对象完整性通过 evaluator `inspect` 复核（ADR-002 B1）；uncertain 不晋升、不续用、换新 attempt
- [ ] 实现方自测可用 O03 的 fake，但正式验收只看 O08

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 实现方票：不得修改 role:acceptance 产物、可信判定代码与冻结规范。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O06 · 重试、审查循环、模式差异、STOP/HALT 与截止守卫

`M2` · `area:orchestrator` · `priority:P0` · `role:implementation` · 依赖：O02

#### 目标
重试、审查循环、模式差异、STOP/HALT 与截止守卫

#### 起点
规范 §4.2、§5.4、§5.5、§5.8、§5.9；verify 与 confirm-findings 的调用方核验见 ADR-002 B2–B4。

#### 依赖
O02

#### 验收标准
- [ ] verify 按 ADR-002 B2 核验 schema 与一致性规则（pass ⇒ checks_total>0 且 passed==total，单向；checks_total=0 ⇒ invalid，是业务结论）；业务结论与接口错误分别映射，调用超时记 unclassified，接口异常绝不视为 PASS
- [ ] inspect 与 confirm-findings 按 B1/B3 核验完整 schema；confirm-findings 采信前核对 review_artifact_hash（原始归档字节哈希）与 target_artifact_hash（CAS 键）；哈希按 ADR-002 A 的格式规则换算比较；可信告警时停止启动，在时限内轮询 halt-status 直到全局 HALT 已生效，否则停止调度、非零退出并标 halt_unconfirmed
- [ ] 只有 confirmed 进入修复；disputed 保留；security_disposition=quarantined 使 job 隔离；不可信审查声明不能触发全局 HALT
- [ ] 评测模式绝不转交 adapter；重试与审查轮数有上限；同一违反重复即 blocked
- [ ] STOP 排空、HALT 立即拒绝新启动
- [ ] 截止守卫使用 KB_NOW 可测；全部故障无需真实调用即可复现

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 实现方票：不得修改 role:acceptance 产物、可信判定代码与冻结规范。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O07 · G1 验收场景集（public + 承诺制 holdout）

`M2` · `area:orchestrator` · `priority:P0` · `role:acceptance` · 依赖：O03

#### 目标
G1 验收场景集（public + 承诺制 holdout）

#### 起点
场景格式规范 §6.5；矩阵 §9.1。作者与 O01/O02/O04/O05/O06 的作者不同家族。

#### 依赖
O03

#### 验收标准
- [ ] public 场景覆盖 §9.1 每一适用行与 ADR-002 列出的 14 个回归场景，每个场景注明 spec_refs；全部对 null-stub 失败
- [ ] holdout ≥3 个：本票只提交其 SHA-256（承诺），内容由作者保管；揭示条件见 O08
- [ ] 报告 oracle 覆盖范围（O0–O8）与其余仅场景断言的性质；写明同沙箱判定污染风险

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 验收方票：作者不得是同一模块实现方票的作者（不同模型家族）。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### O08 · 离线 G1 验收（CI）与机器可读结果

`M2` · `area:orchestrator` · `priority:P0` · 依赖：O01, O04, O05, O06, O07

#### 目标
离线 G1 验收（CI）与机器可读结果

#### 起点
判定使用 `kb-evaltool scenario-judge` 与 oracle（可信代码，不由实现方修改）；执行设施为 O03 PR① 更新后的版本。

#### 依赖
O01, O04, O05, O06, O07

#### 验收标准
- [ ] 揭示顺序：先给被测 commit 打 tag 冻结（`g1-candidate-N`），再公开 holdout 并校验承诺哈希，然后运行；顺序或哈希不符即本次隐藏验收无效
- [ ] "首次隐藏验收成绩"只属于揭示前冻结的那个 commit；揭示后的修复只能报告为"揭示后通过"，不得覆盖首次成绩
- [ ] CI 运行全部 public 场景与已揭示的 holdout；结果绑定被测 commit、套件哈希、判定代码哈希
- [ ] 输出机器可读结果：每场景 verdict、oracle 结果；性质分为 VERIFIED_BY_TRUSTED_ORACLE / SCENARIO_ASSERTED_ONLY
- [ ] 未通过或有争议的项不标 VERIFIED；"编排器 + 真实 supervisor" 固定为 NOT_STARTED
- [ ] O03 后续（O03 已关闭，登记于此）：独立校验器 `v_inspect` 校验 `claim` 的内部取值；补上 #54 的两条 advisory：子进程实际收到两个超时环境变量的测试（不只是 mock `X.kb` 捕获参数），以及 job 状态正例使用独立硬编码的预期集合（不只遍历实现里的集合）
- [ ] 首次运行时收紧 O07 场景 A10："同一组违反重复出现"的断言由 `blocked(unresolved_defect)` 或 `blocked(review_limit)` 收紧为 `blocked(unresolved_defect)`（ChatGPT 复审建议）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B01 · 任务包与运行记录数据契约

`M3` · `area:benchmark` · `priority:P0` · 依赖：P02

#### 目标
任务包与运行记录数据契约

#### 起点
规范 §4.8、§8.3 已定义；rc5 `task-validate` 已实现，本票正式化并补夹具。

#### 依赖
P02

#### 验收标准
- [ ] task.json 字段、check_type、目录结构与 contamination 四字段有 schema 与正反夹具
- [ ] 任务集冻结格式：devset.json + SHA-256；运行记录 run_id 唯一、只追加
- [ ] 不依赖真实 CLI；CI 可测

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B03 · 可信外部 checker 与自检（硬化 rc5 实现）

`M3` · `area:benchmark` · `priority:P0` · `tcb` · 依赖：B01

#### 目标
可信外部 checker 与自检（硬化 rc5 实现）

#### 起点
rc5 已有 judge-driver、judge-answer、answer-selftest、driver-pack。

#### 依赖
B01

#### 验收标准
- [ ] 最终判定只在沙箱外；checks_total=0 → invalid；不读取被测代码可改写的判定文件
- [ ] 超时、无效输入、基础设施错误分别分类
- [ ] 离线测试覆盖正确/错误样本；真实沙箱中的运行在 I02 前由 S06 的 R07/R08 覆盖
- [ ] `FAILURE_CATEGORIES` 与 §5.4 一致
- [ ] `task-validate` 核对 `task_id` 与目录名一致、拒绝空的 `ref/` 和 `wrong/`、`version` 拒绝 bool
- [ ] driver 自检：参考解 pass、错误解 fail（B01 合同 T16）

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B04 · 评测记录与分维度报告

`M3` · `area:benchmark` · `priority:P1` · 依赖：B01

#### 目标
评测记录与分维度报告

#### 起点
rc5 `kb-relay pilot_report` 已有初版。

#### 依赖
B01

#### 验收标准
- [ ] 报告运行数、通过数、首次通过、按维度结果、耗时、原生用量（缺失写 unavailable）、人工介入次数
- [ ] mismatch（附分子分母）、invalid_delivery、undeterminable、absent/malformed 分开统计
- [ ] 不出现加权总分、排名或显著性结论；导出不含 claim 原文与原始 stdout
- [ ] `uncovered.jsonl`（因 provider 未获准而跳过的 stage×provider，来自 I01）进入 `pilot_report`，报告中单列"未覆盖"，不与失败或通过混计

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B02a · Pilot 任务包：合成 Bug 修复

`M3` · `area:benchmark` · `priority:P0` · 依赖：B01, B03

#### 目标
Pilot 任务包：合成 Bug 修复

#### 起点
格式见规范 §8.3；dimension=`engineering`。

#### 依赖
B01, B03

#### 验收标准
- [ ] 通过 `kb-evaltool task-validate`；参考正确解判 pass、至少一个错误解判 fail（语义判定，非字节差异）
- [ ] 只用结构孪生与虚构数据，无私有代码或真实日志；记录 author_family
- [ ] 写明资源上限与边界情况；`check/expected.json` 不进入被测输入

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B02b · Pilot 任务包：并发与状态一致性

`M3` · `area:benchmark` · `priority:P0` · 依赖：B01, B03

#### 目标
Pilot 任务包：并发与状态一致性

#### 起点
格式见规范 §8.3；dimension=`engineering`。

#### 依赖
B01, B03

#### 验收标准
- [ ] 通过 `kb-evaltool task-validate`；参考正确解判 pass、至少一个错误解判 fail（语义判定，非字节差异）
- [ ] 只用结构孪生与虚构数据，无私有代码或真实日志；记录 author_family
- [ ] 写明资源上限与边界情况；`check/expected.json` 不进入被测输入

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B02c · Pilot 任务包：根据日志定位故障

`M3` · `area:benchmark` · `priority:P0` · 依赖：B01, B03

#### 目标
Pilot 任务包：根据日志定位故障

#### 起点
格式见规范 §8.3；dimension=`troubleshooting`。

#### 依赖
B01, B03

#### 验收标准
- [ ] 通过 `kb-evaltool task-validate`；参考正确解判 pass、至少一个错误解判 fail（语义判定，非字节差异）
- [ ] 只用结构孪生与虚构数据，无私有代码或真实日志；记录 author_family
- [ ] 写明资源上限与边界情况；`check/expected.json` 不进入被测输入

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B02d · Pilot 任务包：多步骤工程任务

`M3` · `area:benchmark` · `priority:P0` · 依赖：B01, B03

#### 目标
Pilot 任务包：多步骤工程任务

#### 起点
格式见规范 §8.3；dimension=`long_horizon`。

#### 依赖
B01, B03

#### 验收标准
- [ ] 通过 `kb-evaltool task-validate`；参考正确解判 pass、至少一个错误解判 fail（语义判定，非字节差异）
- [ ] 只用结构孪生与虚构数据，无私有代码或真实日志；记录 author_family
- [ ] 写明资源上限与边界情况；`check/expected.json` 不进入被测输入

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B02e · Pilot 任务包：数学终答

`M3` · `area:benchmark` · `priority:P0` · 依赖：B01, B03

#### 目标
Pilot 任务包：数学终答

#### 起点
格式见规范 §8.3；dimension=`math`。

#### 依赖
B01, B03

#### 验收标准
- [ ] 通过 `kb-evaltool task-validate`；参考正确解判 pass、至少一个错误解判 fail（语义判定，非字节差异）
- [ ] 只用结构孪生与虚构数据，无私有代码或真实日志；记录 author_family
- [ ] 写明资源上限与边界情况；`check/expected.json` 不进入被测输入

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B02f · Pilot 任务包：文件与工具操作

`M3` · `area:benchmark` · `priority:P0` · 依赖：B01, B03

#### 目标
Pilot 任务包：文件与工具操作

#### 起点
格式见规范 §8.3；dimension=`tool_use`。

#### 依赖
B01, B03

#### 验收标准
- [ ] 通过 `kb-evaltool task-validate`；参考正确解判 pass、至少一个错误解判 fail（语义判定，非字节差异）
- [ ] 只用结构孪生与虚构数据，无私有代码或真实日志；记录 author_family
- [ ] 写明资源上限与边界情况；`check/expected.json` 不进入被测输入

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### B05 · 冻结 Development Set 与离线 mock 端到端

`M3` · `area:benchmark` · `priority:P0` · 依赖：B02a, B02b, B02c, B02d, B02e, B02f, B03, B04

#### 目标
冻结 Development Set 与离线 mock 端到端

#### 起点
mock 端到端用参考解/错误解充当"Agent 产物"，不调用任何模型。

#### 依赖
B02a, B02b, B02c, B02d, B02e, B02f, B03, B04

#### 验收标准
- [ ] 六个任务全部自检通过；生成 devset.json 与其 SHA-256
- [ ] mock 运行产生可复现的运行记录与 B04 报告（两次运行结果一致）
- [ ] 明确声明：未做真实 Agent 评测；真实运行受 M4 门禁约束
- [ ] 已存在冻结记录（`devset.json` 与 `devset.sha256`）时，G2 重跑拒绝重新冻结，除非 koi 显式作废旧的冻结；有测试
- [ ] 已停用 provider 所编写任务的处理（技术负责人采纳副负责人意见，正式裁定）：**冻结前**，已停用的 provider 所编写的任务排除在 Development Set 之外并保留审计记录；报告中列出这些任务、排除原因和由此造成的覆盖缺口；它们不计入通过，也不计入失败；最低任务数量和自检标准不降低，数量不足时如实标为未完成或 BLOCKED
- [ ] **冻结后**，不擅自改写 `devset.json` 及其哈希，保留历史记录，并在报告中写明这一事件的影响；只有 koi 显式作废旧的冻结后，才能重新冻结并重新绑定验收证据；不同任务集上的成绩不得混在一起比较
- [ ] 可信安全告警，或者风险尚未排除的情况，仍然按 HALT 和隔离规则处理；保留历史冻结记录，不代表可以继续使用有风险的产物

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### I01 · Relay 门禁修订：分离 relay 实机门禁与编排器 G1 门禁（含 g1_report 缺陷）

`M4` · `area:integration` · `priority:P0` · `tcb` · 依赖：P02

#### 目标
Relay 门禁修订：分离 relay 实机门禁与编排器 G1 门禁（含 g1_report 缺陷）

#### 起点
离线代码票。rc5 的 `g1_report()` 有已复现缺陷：只有一条通过的场景记录、且缺少 S3/S5 阶段时仍可能返回 G1_PASS。ADR-001 第 6 条定义两个门禁。

#### 依赖
P02

#### 验收标准
- [ ] `relay-gate.json`（Pilot 用）要求同时满足：G0_PASS；该 provider 的 C01–C08 全部 PASS 且未被停用；有效授权（执行时 policy_hash 复核）；真实 supervisor 验收（I02）；E01 独立功能验证；B05 任务集冻结哈希与自检；可信环境与产物完整性（策略与 TCB 文件哈希、devset 哈希在启动时复核）
- [ ] `g1-gate.json`（编排器用）检查完整的必需阶段清单与场景清单：缺失或重复的阶段/场景记录一律拒绝；场景清单必须与冻结套件的清单逐项相等；结果绑定被测编排器产物哈希、套件哈希与每条证据哈希
- [ ] 门禁记录可信组件（TCB、判定代码）哈希；当前哈希不一致时旧 PASS 失效，必须重跑（ADR-001 第 7 条）
- [ ] 有效截止时间 = min(koi 授权窗口, 已知 provider 使用限制)；同步修改 g0-host.ps1 的提示文字（ADR-001 第 4 条）
- [ ] 离线回归：复现上述 g1_report 缺陷的测试先失败后通过；每个门禁条件缺一项即拒绝
- [ ] relay public 列表包含验收套件中的 fake-evaluator 目录（`acceptance/fake-evaluator`），旧的 mock-agent 入口提示同步更新

#### 预期结束状态
VERIFIED（离线）；实机部分由 I02、I03 承接

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### I02 · Relay 实机验收：真实 supervisor 探针与 E01

`M4` · `area:integration` · `priority:P0` · `needs:koi` · `tcb` · 依赖：S07, I01

#### 目标
Relay 实机验收：真实 supervisor 探针与 E01

#### 起点
在 kb-lab 内运行 `kb-probe integration` 与 E01；不涉及编排器。

#### 依赖
S07, I01

#### 验收标准
- [ ] 真实 supervisor 探针全部 PASS；E01：构建 → 独立功能检查 → 审查，如实标为"交接验证，无修复循环"
- [ ] 写出 relay 实机验收证据，并绑定 TCB 哈希；被停用的 provider 不参与
- [ ] 不宣称编排器已接入真实 supervisor

#### 预期结束状态
VERIFIED 或 BLOCKED

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### I03 · 编排器 G1 在 kb-lab 内可信复跑

`M4` · `area:integration` · `priority:P1` · `needs:koi` · `tcb` · 依赖：I01, O08, S07

#### 目标
编排器 G1 在 kb-lab 内可信复跑

#### 起点
ADR-001 第 3 条：CI 结果不是真实执行门禁。本票不阻塞 Pilot。

#### 依赖
I01, O08, S07

#### 验收标准
- [ ] 在 kb-lab 沙箱内对 O08 的同一 commit 复跑全部场景，写出 `g1-gate.json`；被测产物哈希与 O08 一致
- [ ] 复跑结果与 CI 结果不一致时，以复跑为准并登记差异
- [ ] "编排器 + 真实 supervisor"仍为 NOT_STARTED（F01）

#### 预期结束状态
VERIFIED 或 BLOCKED

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### I04 · 真实单 Agent Development Pilot（S-A、S-B）

`M4` · `area:integration` · `priority:P0` · `needs:koi` · 依赖：I02, B05

#### 目标
真实单 Agent Development Pilot（S-A、S-B）

#### 起点
koi 先执行 `-Stage Authorize -Tier benchmark`；启动前 relay 必须读到有效的 `relay-gate.json`。不依赖 O08。

#### 依赖
I02, B05

#### 验收标准
- [ ] 同一冻结任务集分别运行 S-A、S-B；评测中禁止转交；任务集哈希与 B05 一致
- [ ] 配置、CLI 版本、原生用量、异常与基础设施事件原样保留
- [ ] 额度不足时按实际覆盖交付，未完成项保留为 NOT_STARTED/BLOCKED
- [ ] pilot 记录必须带 `run_id`；`contamination` 取值符合 B01 合同（不能是 "see G0 C06"）
- [ ] 导出过滤（B01 合同 R23）；devset 哈希在 pilot 开始前重算（D18）；运行日志只追加（R22）；外部输入经 `loads_strict`（X04）
- [ ] `pilot()` 第二次读取 `devset.json` 时也使用严格解析（重复键、NaN/Infinity、非有限数），并直接解析已校验哈希的那份字节（避免二次读取的 TOCTOU 窗口）；`uncovered.jsonl`、`pilot-results.jsonl` 等记录文件同样使用严格解析；有负例测试

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### I05 · 双 Agent 协作案例（2–3 个）

`M4` · `area:integration` · `priority:P1` · `needs:koi` · 依赖：I04

#### 目标
双 Agent 协作案例（2–3 个）

#### 起点
经 relay 执行；不引入新的编排路径。

#### 依赖
I04

#### 验收标准
- [ ] 2–3 个案例，记录双方全部资源与人工介入
- [ ] 只做案例研究，不宣称统计显著或因果收益
- [ ] 报告注明真实编排器未集成

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### F01 · 非 root 编排器接入真实 supervisor

`M5` · `area:future` · `priority:P2` · `tcb` · 依赖：I03

#### 目标
非 root 编排器接入真实 supervisor

#### 起点
需独立 ADR；包含 ADR-002 留给 F01 的部分：真实 supervisor 的 artifact_path 只读交接与快照不可变性、真实 evaluator（kb-evaltool 适配）、evaluator 经固定特权入口发起完整 HALT、supervisor `halt-status`、mock agent 真实集成。

#### 依赖
I03

#### 验收标准
- [ ] 最小权限固定接口，不授予任意 sudo/systemd
- [ ] artifact_path 交接：路径限制在 supervisor 专属只读目录，编排器 uid 只有读权限，快照写入后不可变（验收需有越权写入与替换的反例）
- [ ] 集成故障注入与边界验收通过后才启用
- [ ] 不影响已验收的 relay

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 触及可信基：需跨家族审查并由 koi 批准合并。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### F02 · Holdout 与同源偏好实验

`M5` · `area:future` · `priority:P2` · 依赖：B05

#### 目标
Holdout 与同源偏好实验

#### 起点
需独立 ADR。

#### 依赖
B05

#### 验收标准
- [ ] 共同任务集、冻结哈希、来源与污染标记
- [ ] 同源/异源分别报告
- [ ] 不宣称训练污染已排除

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。

### F03 · 同 Agent 自审对照组与人工盲评

`M5` · `area:future` · `priority:P2` · `needs:koi` · 依赖：I04

#### 目标
同 Agent 自审对照组与人工盲评

#### 起点
需独立 ADR。

#### 依赖
I04

#### 验收标准
- [ ] S-A+、S-B+ 对照，记录资源预算差异
- [ ] 教学、表达、决策由 koi 参与设计评分并盲评
- [ ] 样本不足只做描述性报告

#### 交付证据
- [ ] PR 描述含变更摘要与复现命令（`bash tests/run_all.sh` 或本票指定命令）
- [ ] 测试输出、已知限制、未验证项写入 PR
- [ ] 结束状态：VERIFIED / IMPLEMENTED_NOT_VERIFIED / BLOCKED / NOT_STARTED（规则见 CONTRIBUTING §5）

#### 约束
- 需要 koi 本人操作或批准，Agent 不得领取或代为执行。
- 禁止：push/合并未经 koi 批准、登录、付费、修改全局配置、在 kb-lab 以外运行真实 Agent。
