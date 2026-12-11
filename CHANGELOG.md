# rc5 之后的可信基修订

## S06：首次实机 G0a 失败后的修复（尚未实机复跑）

| 问题 | 修复 | 文件 |
|---|---|---|
| `main()` 的 umask 077 使 `mkdir(d, 0o711)` 建出 0700，agent 与 kb-sbx 进不了工作目录，prepare 和 sbx-run 解包失败 | 创建后经不跟随符号链接的句柄 `fchmod`；`kb-evaltool extract` 的 0755/0644 同样处理，遇到符号链接或类型不符即解包失败 | g0/kb-supervisor, g0/lib/kb_evaltool.py |
| 解包与 `systemd-run` 的失败原因丢失 | stderr 转义、截断到 4096 字节后写入 `prepare_failed`、`extract_failed`、`launch_failed` | g0/kb-supervisor |
| apt 的 Node 18 低于 claude-code 声明的 `>=22` | 改装固定版本 Node 22.24.0 官方 tarball，校验 SHA-256；位于 `/opt/kb/node` | g0/kb-provision.sh |
| 宿主脚本根目录写死；`g0-status.json` 未导出 | 根目录取脚本所在目录的上一级并检查字符；`Export` 导出 `g0-status.json`，确认 `YES-G0A` 后删除上一轮的旧报告 | g0/g0-host.ps1 |
| 部分原生命令的退出码未参与判定：发行版枚举失败仍可能继续安装；报告读取失败仍写文件、仍以 0 退出；`idle-check`、`summary` 的退出码被丢弃 | 枚举失败即停；报告只在命令退出 0 后写入，两份 G0 报告为必需，导出失败时明确提示并以非零退出，G1 / Pilot 报告可选；G0a 同时要求这两步退出 0 | g0/g0-host.ps1 |
| `wsl.exe` 在 stderr 打印代理警告，且该 stderr 在 PowerShell 内被重定向时（如 `2>$null`），Windows PowerShell 5.1 在 `Stop` 下抛出异常 | 全部调用经过 `InvokeWsl`（局部 `Continue`，调用前把 `$LASTEXITCODE` 置 -1，以它判定） | g0/g0-host.ps1 |

## S06：第二次实机 G0a 失败后的修复（尚未实机复跑）

| 问题 | 修复 | 文件 |
|---|---|---|
| attempt 单元带 `TemporaryFileSystem=/srv/kb:ro`，`+` 前缀的 `_mark` 钩子也越不过它，写 `/srv/kb/attempts/<id>/meta/` 下的 mark 报 `FileNotFoundError`，8 个 attempt 全部未启动 | mark 移到 `/var/lib/kb/marks/<attempt\|evalrun>/<id>/{started,stopped}`；id 目录（root，0700）由 prepare、sbx-run 在单元外创建，钩子不建目录；`meta/` 里的旧位置不再读写，没有兼容回退 | g0/kb-supervisor, g0/kb-provision.sh |

# koi-bench v0.1.0-rc5 CHANGELOG（rc4 → rc5，只修缺陷，不改架构）

| 缺陷 | 修复 | 文件 | 验证程度 |
|---|---|---|---|
| R5-01 必需探针错误放行 | `evaluate` 重写：必需探针必须恰好为 PASS；`critical` 对必需探针无效；拒绝未知结果、重复 ID、非法字段；WARN 只放行明确清单（仅 `R01-systemd`） | g0/kb-probe | 已复测：tests/test_probe_eval.py 共 14 项，包含 ChatGPT 的复现代码 |
| R5-02 PowerShell 返回值污染 | `InKbRc` 把输出送到 `Out-Host`，只返回一个 `[int]`；`Wsl` 不再向管道输出；新增 `InKbLog`；调用处断言 `$rc -is [int]` | g0/g0-host.ps1 | **仅静态修改**。tests/test_host.ps1（解析器检查 + mock wsl.exe 输出多行、退出码 0/1/3）已写好，但**未运行**，因为我的环境里没有 PowerShell |
| R5-03 被拒条目仍可能被接受 | `rejected_count != 0` 即判为 invalid_output | g0/kb-relay `is_acceptable` | 已复测（mock） |
| R5-04 不确定执行的产物进入后续流程 | 拆分为 `evidence_artifact`（仅审计）与 `accepted_artifact`；所有下游只用后者；未被接受的审查结果被忽略 | g0/kb-relay | 已复测（mock），覆盖 uncertain、非 success、malformed claim、inspect 失败 |
| R5-05 阶段门禁与 E01 判定不足 | 新增 `reports/g1-gate.json`；G2 和 Pilot 都要求 `G1_PASS`；Pilot 还要求 Development Set 冻结哈希一致；E01 增加 relay 自带的确定性功能检查，并改名为"交接验证（无修复循环）" | g0/kb-relay | 门禁已复测（mock）；E01 流程**未实机运行** |
| R5-06 C04/C05/C08 执行证据不足 | 执行证据改取 CLI 自己的事件日志（新增 `kb-evaltool tool-evidence`）；Claude adapter 改为 `stream-json --verbose`；answer.json 不再作为执行证据；C05 的 nonce 只放在 README 里 | g0/kb-probe, g0/lib/kb_evaltool.py, g0/kb-provision.sh | 解析逻辑已复测：tests/test_tool_evidence.py，包含伪造文本、只有调用没有结果等反例；**真实 CLI 日志格式 VERIFY** |
| 执行时授权校验 | relay 每次启动前重算 `policy_hash`，与批准值不一致即拒绝；同时检查 G0 停用的 provider | g0/kb-relay `gate` | 已复测 |
| HALT 覆盖 | `sbx-run` 也检查 HALT（`launch` 原本就检查） | g0/kb-supervisor | 仅静态；relay 的 HALT 门禁已复测 |
| 资源上限 | attempt 单元加 `LimitFSIZE=256M`（覆盖 stdout 日志）；磁盘剩余少于 5 GB 时拒绝启动 | g0/kb-supervisor, g0/kb-relay | 磁盘检查已复测（gate 测试）；LimitFSIZE 未实机运行 |
| answer 自检 | 改为语义比较（规范化 JSON 值），新增 `kb-evaltool answer-selftest` | g0/kb-relay, g0/lib/kb_evaltool.py | 已复测 |
| 判定污染风险、oracle 覆盖范围 | 写入规范 §12、§9.3；G1 报告区分 `VERIFIED_BY_TRUSTED_ORACLE` 与 `SCENARIO_ASSERTED_ONLY` | spec, g0/kb-relay | 静态 |

## 三类验证状态

- **已复测**：在我的环境中运行 `bash tests/run_all.sh`，结果为：
  - test_evaltool 26 项、test_probe_eval 14 项、test_relay_logic 12 项、test_tool_evidence 11 项全部通过；
  - 4 个玩具场景（正确实现、空实现、重复晋升、缺失 CAS 对象）都得到预期判定；
  - `bash -n` 与 `py_compile` 全部通过。
- **仅静态检查**：g0-host.ps1 的全部改动；supervisor 的 HALT 检查与 LimitFSIZE；规范文本。
- **未实机验证**：WSL、systemd 单元属性、bwrap、cgroup、真实 CLI 的登录、沙箱与事件日志格式、relay 的端到端流程（g1、g2、pilot）、E01。

没有新增模块。新增的只有 evaltool 的两个子命令（tool-evidence、answer-selftest）和测试文件。
