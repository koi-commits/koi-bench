# 编排器交付与状态

在仓库根目录运行以下命令。打包器将 `orchestrator/kb.py` 原样写入交付目录根部的 `kb.py`。交付目录应使用新的路径，入口执行时只依赖 Python 标准库。

~~~sh
python3 tools/package_orchestrator.py /path/to/deliverable
python3 -I -B /path/to/deliverable/kb.py --root /path/to/state init
python3 -I -B /path/to/deliverable/kb.py --root /path/to/state submit manifest.json
python3 -I -B /path/to/deliverable/kb.py --root /path/to/state status --json
~~~

`state.sqlite3` 是登记、状态和事件的依据。初始化会导入 O01 留下的规范化登记文件。存在 ID 冲突或不符合当前合同的旧登记时，初始化失败且保留原文件。新的登记文件写入顺序为临时文件、文件 fsync、rename、目录 fsync、SQLite 提交。SQLite 状态事务使用 `synchronous=EXTRA`，数据库初始化也同步目录。打包、登记和状态目录的持久性以 Linux 文件系统为验收环境。

O02 提供 `init`、`submit`、`status --json` 和状态 API。调用方提供 supervisor 的 `prepare`、`launch` 操作，调用失败时抛出异常，已提交的 `planned` 交由 O05 保守恢复。CAS 与晋升写入由 O04 完成，调度、重试与 STOP/HALT 处理由 O06 完成，集成验收由 O08 承接。评测 recipe 的 `record` 使用 §5.1 给出的 `promote` 阶段表示最终登记步骤。

## 状态转换

### Job

状态取值遵守 §5.1 和 ADR-003 C。规范没有规定完整的 job 转换图，以下边是 O02 的实现选择。

| 起点 | 可到达的状态 | 条件 |
| --- | --- | --- |
| `queued` | `active`、`blocked(reason)`、`cancelled` | |
| `active` | `promoted`、`failed`、`blocked(reason)`、`quarantined(reason)`、`cancelled` | 进入 `promoted` 要求当前阶段为 `promote`，且已有晋升记录（§5.7） |
| `blocked(reason)` | `active`、`cancelled` | |
| `promoted`、`failed`、`cancelled`、`quarantined(reason)` | 无常规出边 | |
| `active`、`blocked(reason)`、`promoted`、`failed`、`cancelled` | `quarantined(integrity)`、`quarantined(logic_error)` | 已有晋升记录时适用的恢复入口。隔离原因来自 §5.7 |

### Attempt

| 起点 | 可到达的状态 | 依据 |
| --- | --- | --- |
| `planned` | `running` | §5.2 主链 |
| `running` | `exited` | §5.2 主链 |
| `exited` | `collected` | §5.2 主链 |
| `planned`、`running` | `uncertain`、`infra_error`、`cancelled` | §5.2 规定终止状态；O02 选择在这两个阶段开放相应转换 |
| `collected`、`uncertain`、`infra_error`、`cancelled` | 无出边 | O02 实现 |

在 `exited` 或 `collected` 状态，`record_attempt_failure` 可一次性追加 §5.4 的失败类别与对应事件。已记录的类别保持原值，attempt 状态保持原状态。

### Stage

| Recipe | 路径 | 依据 |
| --- | --- | --- |
| `build-review-verify-v1` | `build → verify → review`，随后 `review → fix → verify` 或 `review → promote` | §4.2 |
| `single-v1` | `build → verify → promote` | §4.2 的 `record` 在 O02 中映射为 §5.1 的 `promote` 阶段 |

O02 要求 job 为 `active` 才能推进阶段。进入 `fix` 增加一轮，轮数受 §4.2 的 `max_review_rounds` 限制。按 CX-015 裁定，`deadline_at` 与 `KB_NOW` 拒绝表示未知本地偏移的 `-00:00`。[RFC 3339 §4.3](https://datatracker.ietf.org/doc/html/rfc3339#section-4.3)

实测命令 `python3 -B tests/test_o02_state.py`。转换与写入检查的输出节选如下。

~~~
PASS test_job_status_matrix_accepts_only_lifecycle_edges
PASS test_attempt_matrix_accepts_only_spec_edges
PASS test_recipe_stage_matrices_and_review_rounds
PASS test_record_failure_once_after_exit_or_collection
PASS test_unknown_local_offset_is_rejected
~~~
