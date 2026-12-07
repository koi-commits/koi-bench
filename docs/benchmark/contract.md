# Benchmark 数据契约 v0.1

状态：B01 草案。依据：`g0/spec/koi-bench-spec.md`（rc5）§4.8、§8.3、§10，以及 `g0/lib/kb_evaltool.py`（`task-validate`、`answer-selftest`）和 `g0/kb-relay`（`pilot()`）的实际行为。机器可检验的实现见 `benchmark/records.py`，夹具见 `tests/fixtures/tasks/`。所有 JSON 严格解析：拒绝重复键、NaN/Infinity、未知字段（spec §4）。

## 1 任务包（spec §8.3）

目录 `tasks/<task_id>/`：

| 路径 | 要求 |
|---|---|
| `task.json` | 必需，字段见下 |
| `prompt.md` | 必需 |
| `input/` | 必需（evaltool 不检查，relay 打包时读取） |
| `check/expected.json` | 必需，只在沙箱外使用。driver 型为 `{"results":[...]}`，answer 型为 `{"answer":...}` |
| `check/driver.py`、`check/cases.json`、`check/ref/`、`check/wrong/` | `check_type` 为 `driver` 时必需。`driver.py` 读 `/work/cases.json`，运行 `/work/cand/`，输出 `{"results":[...]}`；`ref/` 是参考正确解（覆盖在 input 之上）；`wrong/` 至少一个错误解 |
| `check/wrong_answer.json` | `check_type` 为 `answer` 时必需，形如 `{"answer":...}` |

`task.json` 字段（恰好这 6 个，多一个少一个都拒绝）：

| 字段 | 规则 |
|---|---|
| `schema_version` | 字符串 `"0.1"` |
| `task_id` | `[a-z0-9][a-z0-9-]{2,47}`，应与目录名一致 |
| `version` | 整数，≥ 1 |
| `dimension` | `engineering`、`long_horizon`、`math`、`troubleshooting`、`research_decision`、`tool_use`、`communication` 之一 |
| `check_type` | `driver` 或 `answer` |
| `title` | 非空字符串，≤ 200 字符 |

自检（spec §8.3）：参考正确解必须 pass，错误解必须 fail。answer 型按规范化 JSON 的**语义**比较，字节不同但值相同的错误答案无效（夹具 `bad-wrong-equals-expected`）。只允许结构孪生和虚构数据；每个任务记录 `author_family`（记在 devset 里，见 §2）。

## 2 任务集冻结（spec §8.3、§8.4）

`g0/kb-relay g2` 把通过自检的任务写入 `devset.json`，同时写 `devset.sha256`（文件内容的 SHA-256，小写 hex）。`pilot` 开始前必须重算并比对，不一致即停止（"Development Set changed after freezing"）。

`devset.json` 顶层字段（恰好这 5 个）：

| 字段 | 规则 |
|---|---|
| `frozen` | 必须为 `true` |
| `frozen_at` | 整数时间戳或字符串 |
| `tasks` | 非空对象；键为 `<author_adapter>:<task_id>` |
| `minimum_target` | 整数，≥ 1（rc5 为 6） |
| `meets_minimum` | 必须等于 `len(tasks) >= minimum_target` |

`tasks` 每项字段：`author_family`、`source`（非空字符串）、`valid`（必须为 `true`）、`errors`、`self_test`、`task`（合法的 task.json）。键的后缀必须等于 `task.task_id`。

哈希口径：relay 对 `json.dumps(devset, sort_keys=True)` 的 UTF-8 字节求 SHA-256（注意：这不是 §4.7 的规范化 JSON，分隔符带空格、非 ASCII 被转义）。`validate_devset(obj, sha256)` 按同一口径重算。

## 3 运行记录（spec §4.8、§10、§8.4）

relay 把每次运行追加为 `pilot-results.jsonl` 的一行 JSON。

- **run_id 唯一**：同一份日志里不得出现两条相同的 `run_id`（`validate_run_log` 检查）。
- **只追加**：记录写入后不修改、不删除；后来的重试是新记录，不覆盖原记录（spec §5.4）。契约层只能检验唯一性和单条合法性，"只追加"由 relay 的 append + fsync 写法保证，不由本契约验证。
- 不进入报告导出：claim 原文和原始 stdout（spec §10）。

字段（必需字段恰好为下列 18 个；可选 3 个来自 spec §4.8；其余一律拒绝）：

| 字段 | 规则 | 来源 |
|---|---|---|
| `run_id` | `[A-Za-z0-9][A-Za-z0-9._-]{0,63}` | 本契约（见"已知差距"） |
| `task_key`、`task_id` | `task_key` 以 `:<task_id>` 结尾；`task_id` 同 §1 | relay |
| `task_version` | 整数 ≥ 1 | §4.8 |
| `dimension` | 同 §1 的 7 个取值 | §4.8 |
| `author_family` | 非空字符串 | §4.8 |
| `adapter` | `claude` 或 `codex` | §8.4 |
| `repeat` | 整数 ≥ 0 | §4.8 `repeat_index` |
| `track` | `S-A`（claude）、`S-B`（codex）、`C`；与 adapter 一致 | §4.8 |
| `dataset_split` | 本期只能是 `development` | §4.8 |
| `attempt_id` | 非空字符串 | relay |
| `outcome` | `exited_ok`、`failed`、`invalid_output`、`infra_error` 或 `null`（rc5 relay 实际产生的值） | relay |
| `failure_category` | `null` 或 spec §5.4 的类别（含 `infra_crash`） | §5.4 |
| `claim` | `null`、`completed`、`partial`、`blocked`、`failed` | §4.4 |
| `claim_status` | `null`、`valid`、`absent`、`malformed` | §4.4 |
| `verification` | `pass`、`fail`、`invalid`、`inconclusive`、`not_judged` | relay |
| `duration_s` | 整数 ≥ 0 | relay |
| `contamination` | 见下 | §4.8 |
| `exposure_status`、`reference_solution_hash`、`evaluator_version`（可选） | 非空字符串 | §4.8 |

整数字段不接受布尔值和浮点数。

### contamination

四个字段**必须全部出现，且不得有其他字段**：`training_data`、`task_exposure`、`same_family_style`、`cross_session_memory`。每项取值只能是以下四种形式之一：

- `unknown`
- `n/a`
- `not_detected(<test>)`：`<test>` 为非空，写明做了什么检测
- `detected(<evidence>)`：`<evidence>` 为非空，写明证据

"未检测到"只能写成 `not_detected(...)`，不能写成"不存在"（spec §4.8）。其他任何字符串（包括 `none`、`not_detected` 不带括号、`not_detected()`、大小写变体）都拒绝。

## 4 已知差距（rc5 实现与本契约的差异）

`g0/` 是可信基，B01 不修改。以下差异由后续票修复：

1. rc5 的 `pilot()` 不写 `run_id`，只写 `attempt_id`。契约要求 `run_id`，真实 rc5 记录会被拒绝。
2. rc5 的 `pilot()` 把 `contamination.cross_session_memory` 写成 `"see G0 C06"`，不属于 §4.8 的四种取值形式，会被拒绝。
3. rc5 的 `pilot()` 不写 `exposure_status`、`reference_solution_hash`、`evaluator_version`（契约中为可选）。
4. `kb_evaltool.FAILURE_CATEGORIES` 不含 relay 实际使用的 `infra_crash`；契约按 spec §5.4 收录。
5. `task-validate` 不检查 `task_id` 与目录名是否一致、`check/ref/` 与 `check/wrong/` 是否非空，也把布尔值当作合法 `version`；契约比它严格，目前由人工或后续校验补齐。
