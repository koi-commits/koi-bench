# 贡献规范（koi-bench）

## 1. 一票一分支一 PR

- 分支命名为 `t/<KEY>-<slug>`，例如 `t/O04-cas`。一张票对应一个 PR，PR 标题以 `[KEY]` 开头。
- 一票多 PR 只能由已批准的 ADR 显式规定，目前唯一的例外是 O03（ADR-002 F）。
- 领票前先确认它依赖的票都已合并。依赖没完成时，不得声称完成了集成验收。
- 同一个文件有交叉修改时，按顺序合并。可以用独立的 worktree，但 **worktree 不是安全沙箱**。
- 每张票都应当是一个独立、可暂停、可验证的增量：中途停下时，把进度和下一步写在票的评论里。

## 2. 两类执行，规则不同

**A 类：普通离线 Ticket 开发**
- 用 koi 现有的 Claude Code 或 Codex 环境，在明确授权的独立工作区里完成，例如 `D:\Claude\koi-bench`、`D:\Codex\koi-bench`，两边各自克隆。
- **不需要等 G0。**
- 只能运行离线测试（`bash tests/run_all.sh` 和本票的单元测试）。
- 不得调用 kb-lab 的任何组件，不得接触任何凭据。

**B 类：由 koi-bench 调度的真实评测，以及无人值守的 Agent 执行**
- 只能在 kb-lab 内进行。
- 必须同时满足：G0 结果、授权层级、执行时复核 policy_hash、relay 门禁或编排器门禁（ADR-001 第 6 条）。
- A 类环境中的任何结果，都不能替代 B 类门禁。

## 3. 谁能做什么

- Agent 可以在自己的工作区里本地提交。**push、创建或合并 PR、在 GitHub 上的任何写操作，每次都要 koi 批准**；禁止 force push。
- 带 `needs:koi` 的票由 koi 本人执行或批准，Agent 不得领取。
- 一律禁止：登录、使用付费 API、修改全局配置（包括 CLAUDE.md、AGENTS.md、CLAUDE_CONFIG_DIR）、在 kb-lab 以外运行真实评测。

## 4. 角色分离

- M2 分工固定：实现方（`role:implementation`）由 Codex 承担，验收方（`role:acceptance`）由 Claude Code 承担。Benchmark 模块可以独立分工。
- 实现方不得修改验收产物、可信判定代码（`g0/lib/kb_evaltool.py` 的判定与 oracle 部分），也不得修改冻结规范。
- PR 的审查者必须与作者来自不同模型家族。审查意见按 `confirmed_defect / security_violation / advisory` 分类，只有 confirmed_defect 和 security_violation 会阻塞合并。
- holdout 的揭示顺序必须遵守 ADR-001 第 2 条。

## 5. 可信基（标签 `tcb`）

- 可信基包括：`g0/kb-supervisor`、`g0/kb-relay`、`g0/kb-probe`、`g0/kb-provision.sh`、`g0/g0-host.ps1`、`g0/lib/*`。
- 修改需要跨家族审查，并由 koi 批准（`.github/CODEOWNERS`）。
- **证据随版本失效**：可信组件或判定代码改动之后，依赖它们的旧验收证据必须重新核验，不能把旧版本的 PASS 直接沿用到新版本（ADR-001 第 7 条）。

## 6. 状态与关票规则

- `VERIFIED`：全部验收项都满足，并附有证据（可复现的命令和输出）。
- `IMPLEMENTED_NOT_VERIFIED`：实现完成，但有验收项只能实机验证。只有当剩余的验证已经由另一张具名的票承接（例如 S06、S07、I02、I03）时，才可以用这个状态关票。
- `BLOCKED`：写明阻塞原因和所需条件，不关票。
- 未验证的能力一律不得标为 VERIFIED。oracle 没有覆盖的性质，只能报告为"场景断言通过"。

## 7. CI

- CI 只运行 `bash tests/run_all.sh`：离线、不联网、不用真实 CLI、不读凭据。
- CI 还会重新生成 Backlog，并与仓库中的版本逐字节比较（P02）。
- CI 结果不是任何真实执行的门禁（ADR-001 第 3 条）。

## 8. 修改规范和 Backlog

- 冻结的规范只能通过两种途径修改：一是提交 ADR PR（`docs/adr/ADR-NNN-*.md`），双方审查后由 koi 批准；二是依据 G0 实测证据修改，证据附在 PR 中。
- 修改 Backlog：先编辑 `tools/backlog_source.py`，再运行 `python3 tools/gen_backlog.py`，然后在 PR 中用 `tools/create_github_backlog.py --mode update --keys ...` 的 dry-run 输出展示改动。

## 9. 运维提示

- relay 读取的 gate 相关 JSON（`authorization.json`、`deadlines.json`、`reports/*.json` 等）带 UTF-8 BOM 时会被拒绝（fail closed，保持不变）。在 Windows 上用工具写入这类文件时不要带 BOM。
