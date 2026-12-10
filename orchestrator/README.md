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
