# 一次性 Bootstrap（不属于 Ticket 流程）

Bootstrap 只做一件事：把这个初始化包变成一个私有仓库，并导入里程碑、标签和 Issues。完成之后，所有工作都走 Ticket → PR 流程，第一张票是 P01。以下全部步骤由 koi 本人执行，约 15 分钟。

## 0. 前提（koi 的电脑上）

- 已安装 Git for Windows（自带 Git Bash 和 `sha256sum`）。
- 已安装 GitHub CLI，并且 koi 已经亲自执行过 `gh auth login`。
- 已安装 Python 3（`python --version` 能输出版本号）。如果没有，是否安装由 koi 决定。

## 1. 解压并校验（在 Git Bash 中执行）

```bash
mkdir -p /d/koi-bench && cd /d/koi-bench
unzip koi-bench-repo-init.zip -d repo && cd repo
sha256sum -c SHA256SUMS                 # 初始化包内所有文件
sha256sum -c baseline/rc5.SHA256SUMS    # rc5 原始文件（g0/、tests/、CHANGELOG.md）
python tools/gen_backlog.py             # 必须输出 OK: 35 issues ...
bash tests/run_all.sh                   # 离线回归，必须全部 PASS
```

任何一步失败，就停下来，把输出发回聊天。

## 2. 首个提交

```bash
git init -b main
git add -A
git commit -m "bootstrap: rc5 development baseline, spec v0.1.0 (pending P01), ADR-001, backlog v1.1"
python tools/gen_backlog.py && git status --porcelain   # 第二条命令不得输出任何内容
```

## 3. 创建私有远程仓库并推送（每次 push 都由 koi 本人确认）

```bash
gh repo create koi-commits/koi-bench --private --source . --remote origin   # 仓库名按需修改
git push -u origin main
```

## 4. 导入 Backlog

```bash
python tools/create_github_backlog.py --repo koi-commits/koi-bench --mode create            # dry-run，先通读输出
python tools/create_github_backlog.py --repo koi-commits/koi-bench --mode create --apply    # koi 确认后再执行
```

- 中途失败：用 `--mode resume --apply` 继续。这个模式只补建缺失的 Issue，不会改写已有 Issue 的正文。
- 导入成功后会生成 `backlog/import-state.json`。它随 P01 的 PR 一起提交，**不要**直接推送到 main。

## 5. 结束

Bootstrap 到此完成。下一步是领取 P01：核验这次导入，并正式接受规范和 ADR-001。

Agent 要领票时，各自在授权工作区里克隆一份（例如 `D:\Claude\koi-bench`、`D:\Codex\koi-bench`）。分支、提交、PR 的规则见 CONTRIBUTING.md。
