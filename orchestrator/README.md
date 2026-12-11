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
| `exited` | `collected`、`uncertain`、`infra_error`、`cancelled` | §5.2 主链及 CX-020 终止边 |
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

## CAS 与晋升

`State.store_cas(collect, inspect_json)` 接收 supervisor 的 collect 对象及 evaluator 的原始 JSON 响应。它校验 §5.6 与 ADR-002 A、B1 的哈希绑定，只把 repack 的字节存为只读对象。路径采用 `cas/sha256/<ab>/<hex>`。文件 fsync、rename、目录 fsync 后登记字节哈希。存储对象本身只留下审计证据。

`State.promote(job_id, slot, attempt_id, artifact_hash)` 核对已采集 attempt、成功的 service result、有效的 claim 状态、空的 `failure_category`、CAS 实际字节，以及绑定本 job、attempt、evaluator 和产物的 PASS 记录，再提交晋升。同 slot 的同一哈希返回原提交结果。已有晋升的 slot 收到不同哈希时立即进入 `quarantined(logic_error)`，即使新哈希尚无 PASS，原晋升记录仍保留。

`State.recover_cas(inspect)` 在写事务外重新计算对象字节哈希，并通过调用方提供的 evaluator `inspect(path)` 复核规范化哈希。缺失或损坏的晋升对象使 job 在短写事务中进入 `quarantined(integrity)`。某项复核遇到接口错误时继续复核其他对象，提交已确认的隔离后将第一个错误传递给调用方。全部复核完成后，没有晋升的对象列入孤儿报告并保留。可信告警与调度由 O06 处理，CLI 崩溃注入和恢复流程由 O05 接入。编排器始终以不透明字节处理归档。

实测命令 `python3 -B tests/test_o04_cas.py`。输出节选如下。

~~~
PASS test_rename_and_dir_fsync_precede_registration_and_promotion
PASS test_promotion_requires_bound_passing_verification
PASS test_promotion_refuses_attempt_with_recorded_failure
PASS test_same_slot_same_hash_is_idempotent_including_concurrent_calls
PASS test_same_slot_different_hash_quarantines_without_pass_or_cas_object
PASS test_recovery_reinspects_canonical_hash
PASS test_recovery_commits_confirmed_damage_even_when_evaluator_times_out
~~~

## 崩溃与恢复

使用 `kb.py --root DIR recover` 复核 CAS 并根据 supervisor 的 `verdict` 对齐未完成的 attempt。恢复只查询既有 attempt；确认未启动的 attempt 取消，`uncertain` 和 `infra_error` 结束原 attempt。恢复报告列出孤儿 CAS 对象，已提交的最终晋升可以完成 job 状态转换。

O05 的离线 `run --until-idle` 驱动 `single-v1` 的恢复路径，由同一个控制进程串行处理。输入 tar 来自 `DIR/inputs/<input_ref 的 64 位十六进制>.tar`，提交新 intent 前先比对字节哈希。运行遇到仍在执行的 attempt 时交还控制，后续调用根据新的 verdict 继续。工程模式最多进行一次基础设施重试，并受 `max_attempts_per_stage` 限制。按 CX-022 裁定，`uncertain` 消耗一个 attempt 名额，次数用尽时阶段失败。每次重试使用新 attempt ID 和同一冻结输入。

返回快照的 collect 即使有被拒条目也会交给 evaluator 检查。被拒条目仍会使产物成为 `invalid_output`。可信 canary 或 secret fingerprint 告警，以及 supervisor 报告非运行 attempt 清理失败（包括 `unclean` 和 `escaped`），都按 §5.4 记录 `sandbox_violation` 和 HALT 请求，停止后续调度。job 使用 ADR-003 C 的 `quarantined(security_alert)`。完整配方、调度及 HALT 确认由 O06 接入。

`KB_CRASHPOINT=CP1` 至 `CP8` 接受 §6.1 的名称或编号，可附 `:N` 在第 N 次命中时退出 137。CP6 位于 SQLite 事务提交前，CP7 和 CP8 位于对应事务提交后。

实测命令 `python3 -B tests/test_o05_recover.py`。测试使用 O03 fake supervisor 和 evaluator，子进程执行实际退出及重启。输出节选如下。

~~~
PASS test_cp2_launch_is_not_repeated
PASS test_cp6_uncommitted_promotion_rolls_back
PASS test_cp7_committed_promotion_is_finalized_by_recovery
PASS test_cp8_reuses_the_durable_verification
PASS test_uncertain_is_terminal_and_retry_uses_new_id_and_frozen_input
PASS test_uncertain_consumes_the_only_attempt
PASS test_rejected_collect_still_checks_canary_and_halts
PASS test_escaped_status_halts_on_recovery
~~~
