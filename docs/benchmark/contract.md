# Benchmark 数据契约 v0.1

状态：B01 草案（修订 3）。依据：`g0/spec/koi-bench-spec.md`（rc5）§4、§4.8、§8.3、§8.4、§10，以及 `g0/lib/kb_evaltool.py`（`task-validate`、`answer-selftest`）和 `g0/kb-relay`（`g2()`、`pilot()`）的实际行为。机器可检验的实现见 `benchmark/records.py`，夹具见 `tests/fixtures/`，测试见 `tests/test_benchmark_contract.py`。

**来源标注的含义**：`§x` 表示冻结规范的条款；`实现` 表示 rc5 代码的实际行为，规范本身没有写；`本合同约定` 表示 B01 新定的规则，规范没有要求，随本合同变更。

## 0 通用规则

- **所有外部输入都必须经过 `records.loads_strict(data: bytes)`**：拒绝重复键，拒绝 `NaN`、`Infinity`、`-Infinity`，拒绝指数溢出成非有限值的浮点数（如 `1e999`），拒绝嵌套过深（§4 开头"所有 JSON 一律严格解析"）。整数不受影响。解析失败抛 `ValueError`，调用方必须当作输入非法处理。
- 所有校验函数只返回错误列表（空列表 = 合法），**对任意 JSON 值都不抛异常**：先做类型检查（`bool` 不算整数，`float` 不算整数），再做集合成员判断和正则匹配。
- **错误信息格式**：每条错误都以规则编号加冒号开头，例如 `T09: missing check/expected.json`。规则编号与第 4 节对照表一致（T、D、R、X 加两位数字）。嵌套的错误保持外层规则编号在最前：运行日志里的单条记录错误写成 `R07: record 1: dimension`，devset 里嵌套的 `task` 错误写成 `D14: task <key>: T06: dimension`。
- **非字符串键**：外部输入只会是标准 JSON 值（对象的键一定是字符串），所以非字符串键不会出现在 `loads_strict` 的结果里。校验函数仍然在最前面检查任意深度的非字符串键，发现即返回 `X03: non-string key ...`，这是防御性检查，不是对外部输入的承诺。
- **读取失败与值为 null 是两件事**：任务包目录校验用专门的哨兵表示"文件缺失、读取失败或不是严格 JSON"，与"解析成功、值为 `null`"区分开。`task.json`、`check/expected.json`、`check/wrong_answer.json` 整体为 `null` 时，分别报 T01、T12、T13。
- `validate_task_dir` 的参数必须是 `str` 或 `os.PathLike`，否则返回 `["T00: ..."]`，不抛异常。
- 所有对象（包括 `contamination`、`self_test` 和 devset 条目）一律**不允许未知字段，也不允许缺字段**。
- 本合同是数据契约，不是政策。"只允许结构孪生和虚构数据，禁止使用真实私有数据"（§8.3）是对任务作者的要求，不由校验器检查。

## 1 任务包（§8.3）

目录 `tasks/<task_id>/`：

| 路径 | 要求 |
|---|---|
| `task.json` | 必需，字段见下 |
| `prompt.md` | 必需 |
| `input/` | 必需（目录） |
| `check/expected.json` | 必需，只在沙箱外使用。driver 型恰好为 `{"results":[...]}`（非空列表）；answer 型恰好为 `{"answer":<非 null>}` |
| `check/driver.py`、`check/cases.json`、`check/ref/`、`check/wrong/` | `check_type` 为 `driver` 时必需。`ref/`（参考正确解）和 `wrong/`（至少一个错误解）都必须至少含一个文件 |
| `check/wrong_answer.json` | `check_type` 为 `answer` 时必需，恰好为 `{"answer":<非 null>}` |

`task.json` 字段（恰好这 6 个）：

| 字段 | 规则 |
|---|---|
| `schema_version` | 字符串 `"0.1"` |
| `task_id` | `[a-z0-9][a-z0-9-]{2,47}`，且等于目录名 |
| `version` | 整数，≥ 1 |
| `dimension` | `engineering`、`long_horizon`、`math`、`troubleshooting`、`research_decision`、`tool_use`、`communication` 之一 |
| `check_type` | `driver` 或 `answer` |
| `title` | 非空字符串，≤ 200 字符（非空是本合同约定；rc5 只检查类型和最大长度） |

自检（§8.3）：参考正确解必须 pass，错误解必须 fail。answer 型按规范化 JSON 的**语义**比较，字节不同但值相同的错误答案无效。driver 型自检要执行任务代码，静态校验器做不了（归 B03）。

## 2 任务集冻结（§8.3、§8.4）

`g0/kb-relay g2` 把通过自检的任务写入 `devset.json`，同时写 `devset.sha256`（文件内容的 SHA-256，小写 hex，无换行）。`pilot` 开始前必须重算并比对，不一致即停止。

`devset.json` 顶层字段（恰好 5 个）：

| 字段 | 规则 |
|---|---|
| `frozen` | 必须为 `true` |
| `frozen_at` | 有限的整数或浮点数（rc5 写 `time.time()`，是浮点数）；也接受非空字符串。`bool`、`NaN`、`±Infinity` 拒绝 |
| `tasks` | 非空对象；键为 `<author>:<task_id>`，`<author>` 只能是 `claude` 或 `codex` |
| `minimum_target` | 整数，≥ 1（rc5 为 6） |
| `meets_minimum` | 布尔值，必须等于 `len(tasks) >= minimum_target` |

`tasks` 每项字段（恰好 6 个，均来自 rc5 `g2()` 写出的结构）：

| 字段 | 规则 |
|---|---|
| `author_family` | 与键的作者前缀一致：`claude` → `anthropic`，`codex` → `openai` |
| `source` | `sha256:` + 64 位小写十六进制（作者产物的 CAS 哈希） |
| `valid` | 必须为 `true` |
| `errors` | 必须为空列表（`task-validate` 的错误列表） |
| `self_test` | driver 型恰好 `{"ref":"pass","wrong":"fail"}`；answer 型恰好 `{"ok":true,"expected_judges":"pass","wrong_judges":"fail"}`（`answer-selftest` 的输出）。形状必须与 `task.check_type` 对应 |
| `task` | 合法的 `task.json`，且 `task_id` 等于键的后缀 |

哈希口径：relay 对 `json.dumps(devset, sort_keys=True)` 的 UTF-8 字节求 SHA-256（这不是 §4.7 的规范化 JSON，分隔符带空格、非 ASCII 被转义）。`validate_devset(obj, sha256)` 按同一口径重算；`sha256` 参数必须是 64 位小写十六进制。夹具 `tests/fixtures/benchmark/devset-rc5-shape.json` 的结构和序列化与 rc5 写出的完全一致（含浮点 `frozen_at`）。

## 3 运行记录（§4.8、§8.4、§10）

relay 把每次运行追加为 `pilot-results.jsonl` 的一行 JSON。

- **run_id 唯一**：同一份日志里不得出现两条相同的 `run_id`（`validate_run_log` 检查）。本合同约定。
- **只追加**：记录写入后不修改、不删除，重试是新记录。这是本合同约定，由 relay 的追加加 fsync 写法保证，契约层验证不了（归 I04）。注意：§4.6 的"只追加"针对验证记录，§5.4 的"原始记录永远不会被后来成功的重试覆盖"针对 attempt 记录，都不是本日志的规则。
- 不进入报告导出：claim 原文和原始 stdout（§10）。这是报告导出的过滤行为，不是日志内容的规则，列为 R23（集成行为，归 I04）。

字段（必需字段恰好为下列 18 个；可选 3 个来自 §4.8；其余一律拒绝）：

| 字段 | 规则 | 来源 |
|---|---|---|
| `run_id` | `[A-Za-z0-9][A-Za-z0-9._-]{0,63}` | 本合同约定 |
| `task_key` | `<author>:<task_id>`，`<author>` 为 `claude` 或 `codex`，后缀等于 `task_id` | 实现（`pilot()`） |
| `task_id` | 同 §1 | §8.3 |
| `task_version` | 整数，≥ 1 | §4.8 |
| `dimension` | 同 §1 的 7 个取值 | §4.8、实现 |
| `author_family` | 与 `task_key` 的作者前缀一致（`claude`→`anthropic`，`codex`→`openai`） | §4.8、实现 |
| `adapter` | `claude` 或 `codex` | §8.4 |
| `repeat` | 整数，≥ 0 | §4.8（`repeat_index`） |
| `track` | `S-A`（claude）或 `S-B`（codex），必须与 adapter 一致。**`C` 保留：由 E01 定义；当前校验一律拒绝** | §4.8、§8.4 |
| `dataset_split` | 本期只能是 `development` | §4.8 |
| `attempt_id` | 非空字符串 | 实现 |
| `outcome` | `exited_ok`、`failed`、`invalid_output`、`infra_error` 或 `null`（rc5 relay 实际产生的值） | 实现 |
| `failure_category` | `null` 或 §5.4 的类别（含 `infra_crash`） | §5.4 |
| `claim` | `null`、`completed`、`partial`、`blocked`、`failed` | §4.4 |
| `claim_status` | `null`、`valid`、`absent`、`malformed` | §4.4 |
| `verification` | `pass`、`fail`、`invalid`、`inconclusive`、`not_judged` | 实现 |
| `duration_s` | 整数，≥ 0 | 实现 |
| `contamination` | 见下 | §4.8 |
| `exposure_status`（可选） | 非空字符串，≤ 200 字符 | §4.8 列出字段名；取值格式为本合同约定 |
| `reference_solution_hash`（可选） | `sha256:` + 64 位小写十六进制 | §4.8 列出字段名；格式为本合同约定 |
| `evaluator_version`（可选） | 非空字符串，≤ 200 字符 | §4.8 列出字段名；取值格式为本合同约定 |

整数字段不接受布尔值和浮点数。

### contamination（§4.8）

四个字段**必须全部出现，且不得有其他字段**：`training_data`、`task_exposure`、`same_family_style`、`cross_session_memory`。每项取值只能是以下四种形式之一：

- `unknown`
- `n/a`
- `not_detected(<test>)`：`<test>` 为非空，写明做了什么检测
- `detected(<evidence>)`：`<evidence>` 为非空，写明证据

"未检测到"只能写成 `not_detected(...)`，不能写成"不存在"。其他任何字符串（包括 `none`、不带括号的 `not_detected`、`not_detected()`、大小写变体）都拒绝。

## 4 规则 → 测试用例对照表

测试在 `tests/test_benchmark_contract.py`，每条检查的名称以规则编号开头。表中没有测试的规则只允许两种原因：`需执行代码，归 B03`、`集成行为，归 I04`。测试里有一项（`X05`）检查本表与测试一致：表中每条未延期的规则必须至少有一个测试，每个测试的规则编号必须在表中。

| 编号 | 规则 | 来源 | 测试 |
|---|---|---|---|
| T00 | `validate_task_dir` 的参数是 `str` 或 `os.PathLike` | 本合同约定 | 反例：None、整数、bytes、列表、字典、浮点 |
| T01 | `task.json` 是恰好 6 个字段的对象 | §8.3 | 正例：2 个合法包及其同名临时副本；反例：多字段、缺字段、整体为 null、列表、字符串、数字 |
| T02 | `schema_version` 为字符串 `"0.1"` | rc5 实现（§8.3 只列字段名） | 反例：`"0.2"`、数字 |
| T03 | `task_id` 符合格式 | 实现 | 反例（目录同步改名）：大写、过短、49 字符、数字、列表、null；正例：3 和 48 字符 |
| T04 | `task_id` 等于目录名 | 本合同约定 | 反例：目录名不同 |
| T05 | `version` 为整数且 ≥ 1 | 本合同约定 | 反例：0、bool、浮点、字符串 |
| T06 | `dimension` 为 7 个取值之一 | 实现 | 反例：未知值、列表、null |
| T07 | `check_type` 为 driver 或 answer | §8.3 | 反例：其他值 |
| T08 | `title` 非空且 ≤ 200 字符 | 本合同约定 | 反例：空、201 字符；正例：200 字符 |
| T09 | 必需路径 `task.json`、`prompt.md`、`input/`（目录）、`check/expected.json` | §8.3 | 反例：各缺一个（expected.json 两种包型都测）、`input` 是文件、`prompt.md` 是目录 |
| T10 | driver 型需要 `driver.py`、`cases.json`、非空 `ref/`、非空 `wrong/` | §8.3 | 反例：缺 driver.py、driver.py 是目录、缺 cases.json、缺或空 ref、缺或空 wrong、ref 只含空子目录；正例：文件在子目录里 |
| T11 | answer 型需要 `wrong_answer.json` | §8.3 | 反例：缺文件 |
| T12 | `expected.json` 的顶层形状 | §8.3、实现 | 反例：driver 型 8 种、answer 型 7 种（含整体为 null） |
| T13 | `wrong_answer.json` 的顶层形状 | §8.3、实现 | 反例：非对象、整体为 null、列表、多键、answer 为 null、空对象 |
| T14 | answer 型错误答案与正确答案语义不同 | §8.3 | 反例：字节不同值相同、键顺序不同 |
| T15 | 任务包里的 JSON 文件为严格 JSON | §4 | 反例：task.json、expected.json、wrong_answer.json、cases.json 里的真实重复键（直接写原始字节）、NaN、Infinity、`1e999`、非法 JSON、空文件、非 UTF-8、嵌套过深 |
| T16 | driver 型自检：参考解 pass、错误解 fail | §8.3 | 未覆盖：需执行代码，归 B03 |
| T17 | answer 型自检（`answer-selftest`） | §8.3 | 正例、反例（仅 Linux CI） |
| T18 | `task-validate` 接受合法包、拒绝非法包 | 实现 | 正例 2、反例 3（仅 Linux CI） |
| D01 | devset 顶层恰好 5 个字段 | 实现 | 反例：逐个缺字段、未知字段 |
| D02 | `frozen` 为 `true` | 实现 | 反例：false、1 |
| D03 | `frozen_at` 为有限数或非空字符串 | 实现 | 正例：整数、字符串；反例：bool、NaN、±Infinity、空串、列表、null、对象 |
| D04 | `minimum_target` 为整数且 ≥ 1 | 实现 | 反例：0、bool、浮点、字符串、null |
| D05 | `meets_minimum` 为布尔值且等于 `len(tasks) >= minimum_target` | 实现 | 反例：3 种；正例：目标高于任务数且为 false |
| D06 | `tasks` 为非空对象 | §8.3 | 反例：空对象、列表 |
| D07 | 任务键为 `<claude 或 codex>:<task_id>` | 实现 | 反例：无前缀、未知作者、非法 task_id、空、前缀大写 |
| D08 | 条目恰好 6 个字段 | 实现 | 反例：逐个缺字段、未知字段、非对象 |
| D09 | `author_family` 与键前缀一致 | 实现 | 反例：前缀不符、任意值 |
| D10 | `source` 为 `sha256:` + 64 位十六进制 | 实现 | 反例：无前缀、过短、数字、空、null |
| D11 | `valid` 为 `true` | §8.3 | 反例：false、1 |
| D12 | `errors` 为空列表 | 实现 | 反例：非空列表、null、字符串 |
| D13 | `self_test` 形状与结论正确且与 `check_type` 对应 | §8.3、实现 | 反例：driver 型 ref 未通过、wrong 未失败；answer 型 ok 为 false、判定值不符；未知字段、缺字段、形状错配、null |
| D14 | `task` 合法且 `task_id` 等于键后缀 | 实现 | 反例：非法维度、未知字段、task_id 不一致、非对象 |
| D15 | 记录的 SHA-256 为 64 位小写十六进制 | 实现 | 反例：大写、过短、空、null、数字、0x 前缀 |
| D16 | 记录的 SHA-256 等于内容的哈希（冻结后改动可被发现） | §8.3、实现 | 反例：改标题、新增一个其余部分完全合法的任务（只触发本规则）、错误的哈希 |
| D17 | rc5 写出的真实结构（含浮点 `frozen_at`、两个作者、两种 check_type）通过 | 实现 | 正例：夹具 `devset-rc5-shape.json`，字节与 relay 序列化一致 |
| D18 | `pilot()` 开始前重算 devset 哈希并比对 | 实现 | 未覆盖：集成行为，归 I04 |
| R01 | 恰好 18 个必需字段加 3 个可选字段，无未知字段 | §4.8 | 正例；反例：逐个缺字段、未知字段、非对象 |
| R02 | `run_id` 格式 | 本合同约定 | 反例：空、前导点、空格、过长、数字、列表 |
| R03 | `run_id` 在日志内唯一 | 本合同约定 | 正例：不同 run_id；反例：重复、日志含非法记录、日志不是列表 |
| R04 | `task_key` 格式，且后缀等于 `task_id` | 实现 | 反例：未知前缀、无前缀、后缀不符、非法 task_id |
| R05 | `author_family` 与 `task_key` 前缀一致 | §4.8、实现 | 反例：2 种 |
| R06 | `task_version` 为整数且 ≥ 1 | §4.8 | 反例：0、bool、浮点、字符串 |
| R07 | `dimension` 取值 | §4.8、实现 | 反例：未知值 |
| R08 | `adapter` 为 claude 或 codex | §8.4 | 正例：codex/S-B 记录；反例：未知 adapter |
| R09 | `repeat` 为整数且 ≥ 0 | §4.8 | 反例：负数、bool |
| R10 | `track` 与 adapter 一致；`C` 一律拒绝 | §4.8、§8.4 | 反例：错配 2 种、`C` 配 claude 和 codex |
| R11 | `dataset_split` 只能是 `development` | §4.8 | 反例：`test` |
| R12 | `attempt_id` 非空字符串 | 实现 | 反例：空串 |
| R13 | `outcome` 取值 | 实现 | 正例：null；反例：未知值 |
| R14 | `failure_category` 取值 | §5.4 | 正例：`infra_crash`；反例：未知值 |
| R15 | `claim` 取值 | §4.4 | 反例：未知值 |
| R16 | `claim_status` 取值 | §4.4 | 反例：未知值 |
| R17 | `verification` 取值 | 实现 | 反例：未知值 |
| R18 | `duration_s` 为整数且 ≥ 0 | 实现 | 反例：负数、浮点、bool、字符串 |
| R19 | 可选字段 `exposure_status`、`reference_solution_hash`、`evaluator_version` | §4.8、本合同约定 | 正例：全部可选字段、只有哈希、两个字符串字段正好 200 字符；反例：哈希 5 种、空的另外两个、两个字符串字段 201 字符 |
| R20 | `contamination` 恰好 4 个字段 | §4.8 | 反例：缺字段、未知字段、非对象 |
| R21 | `contamination` 取值形式 | §4.8 | 正例：4 种形式；反例：11 种 |
| R22 | 运行记录日志只追加写入 | 本合同约定 | 未覆盖：集成行为，归 I04 |
| R23 | 报告导出不含 claim 原文和原始 stdout | §10 | 未覆盖：集成行为，归 I04 |
| X01 | `loads_strict` 拒绝重复键 | §4 | 正例：普通 JSON；反例：顶层、嵌套、列表内 |
| X02 | `loads_strict` 拒绝 NaN、Infinity、-Infinity、指数溢出的浮点数，整数不受影响 | §4 | 反例：NaN、Infinity、`1e999` 等 4 种溢出、非法 UTF-8、尾部垃圾、嵌套过深；正例：大而有限的浮点数、400 位整数 |
| X03 | 任意类型输入只返回错误列表，不抛异常；错误以拥有该字段的规则编号开头；非字符串键返回 `X03: ...`（防御性检查） | 本合同约定 | 模糊测试：每个字段代入 14 种错误值并断言规则编号（devset 用被测文档的正确哈希）；整体输入；10 种位置的非字符串键 |
| X04 | 外部输入必须经过 `loads_strict` | 本合同约定 | 未覆盖：集成行为，归 I04 |

## 5 已知差距（rc5 实现与本合同的差异）

`g0/` 是可信基，B01 不修改。以下差异由后续票修复：

1. rc5 的 `pilot()` 不写 `run_id`，只写 `attempt_id`。本合同要求 `run_id`，真实 rc5 记录会被拒绝。
2. rc5 的 `pilot()` 把 `contamination.cross_session_memory` 写成 `"see G0 C06"`，不属于 §4.8 的四种取值形式，会被拒绝。
3. rc5 的 `pilot()` 不写 `exposure_status`、`reference_solution_hash`、`evaluator_version`（本合同中为可选）。
4. `kb_evaltool.FAILURE_CATEGORIES` 不含 relay 实际使用的 `infra_crash`；本合同按 §5.4 收录。
5. `task-validate` 不检查 `task_id` 与目录名是否一致、`check/ref/` 与 `check/wrong/` 是否非空，也把布尔值当作合法 `version`；本合同由 `validate_task_dir` 补齐。
6. `answer-selftest` 在错误答案与正确答案语义相同时仍以退出码 0 返回 `ok:false`，调用方必须读字段。
