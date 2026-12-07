# koi-bench

这个仓库的目标：以最少的人工介入，得到可以长期复用、并且经过验证的 AI 工程资产。它由两个逻辑模块组成：

- **orchestrator**：通用的 job/attempt 编排器；
- **benchmark**：koi 个人的 Development Baseline 评测。

**现状**：rc5 是开发基线，不是经过安全认证的真实执行版本。凡是依赖 WSL、systemd、bwrap 或真实 CLI 的代码，都**尚未在实机上验证**，后续验证工作都登记在 Tickets 中。

**非目标**：不发布模型综合排名，不设加权总分，没有整体交付截止日期。

| 位置 | 内容 |
|---|---|
| `docs/spec/FROZEN.md` | 冻结的规范 v0.1.0，以及优先级规则 |
| `docs/adr/` | 架构决策记录，首篇为 ADR-001（增量开发、两个门禁） |
| `g0/`、`tests/`、`CHANGELOG.md` | rc5 原始文件，可用 `baseline/rc5.SHA256SUMS` 校验 |
| `baseline/` | rc4 与 rc5 的原始 ZIP 包 |
| `backlog/` | 由生成器产出的 Backlog，请勿手改 |
| `tools/` | Backlog 的单一数据源、生成器和 GitHub 导入脚本 |
| `BOOTSTRAP.md` | 一次性初始化步骤 |
| `CONTRIBUTING.md` | 贡献流程与两类执行的区别 |

快速检查：`bash tests/run_all.sh`

## 校验基线

根目录 SHA256SUMS 描述 tag spec-v0.1.0 时的文件，不随 main 更新。核验：git checkout spec-v0.1.0 && sha256sum -c SHA256SUMS；
rc5 原始文件：git checkout rc5 && sha256sum -c baseline/rc5.SHA256SUMS。
