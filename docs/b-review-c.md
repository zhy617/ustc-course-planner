# B 对 C 查询优化与并发测试的复核

日期：2026-12-17。方式：AI 辅助代码审查及本机实际执行测试，不代表 D 独立验收或 B 本人手工浏览器操作。

## 范围与结论

- [PR #12](https://github.com/zhy617/ustc-course-planner/pull/12)：基线 `3728521`，目标 `5017571183390e351574aedcc3578de73c8644a5`，查询改写、候选复用、003 索引与基准脚本。
- [PR #13](https://github.com/zhy617/ustc-course-planner/pull/13)：目标 `b367d4b6cbd8137af5e51f6455c91b8af178836c`，并发提交/回滚测试与 B 测试迁移期望调整。
- 两个 PR 均由 A 合并；本轮实际回归基线为 `5d87a97ada96e673dce376d487ff549e45b7b49b`。

在上述范围未发现阻断性结构或功能回归。003 与 001/002 兼容，查询结果和顺序、同课程不同班次及并发回滚的自动化检查通过。**原真实快照性能数字尚未独立重现**，本结论限于结构兼容性、查询语义和自动化回归。

## 核对与证据

| 核对点 | 静态依据 | 本轮实测 |
|---|---|---|
| 索引与过滤列一致 | `section_meetings(section_id)` 对应仓储的 ANY 过滤；meeting_id 主键不能替代该索引 | 索引存在、迁移重跑为空、时段结果与基准 SQL 一致 |
| 不重复索引、不改变约束 | 001 已有 `sections(semester, course_code, section_no)` 唯一约束；003 不删除 CHECK/FK/UNIQUE，无 BEGIN/COMMIT | B 迁移、反例、整体回滚及旧库修复测试均通过 |
| 课程列表去重等价 | courses.course_code 为主键，EXISTS 与 JOIN + DISTINCT 返回同一组开课课程，仍按课程号排序 | 比较所有返回字段和顺序，X 只出现一次、空学期为空 |
| 同课程不同班次不合并 | 候选仍按班次计算，资格、冲突和学分逻辑抽出函数复用 | X01 blocked、X02 available；单课程 13 个班次在 limit=10 时全部保留，ALL 查询分页保留 |
| 请求内复用输入 | 页面传入班次、锁课、占位及成绩；空成绩列表不会重新读取，未引入跨请求缓存 | 页面候选与独立接口一致，相关输入各读取一次；空结果边界通过 |
| 并发提交及失败回滚 | #13 用 pg_blocking_pids 观察真实阻塞，第三连接检查已提交数据，不仅依赖 sleep | 成功保留先提交 W9 并新增 X01；后写者外键失败保留 W9、updated_at 及 X02 可用状态 |
| C 对 B 测试的调整 | 比较 `04e3405..5d87a97`：只有两处成功迁移列表增加 003，未删除断言，故障 003 整体回滚测试保留 | 全量 49 项通过，独立 B 验证器通过 |

对应测试位于 `tests/test_backend_pg_integration.py` 的 catalog/workbench/concurrent 用例和 `tests/test_b_constraints_postgresql.py`。全量结果覆盖团队六类验收场景的自动化版本；不是实际双窗口演示。见 [pytest 输出](b-evidence/pytest-followup.txt)、[约束输出](b-evidence/constraints-followup.txt)及[环境和命令](b-verification.md)。

## 性能复现限制

本轮执行官方抓取命令：

```powershell
python scripts/fetch_ustc_catalog.py --semester-id 461 --semester-code 2026-Fall --out ../catalog-review-2026-fall.json
```

官方 endpoint 返回 `HTTP Error 401: Unauthorized`，未取得原基准所需快照。未用模拟数据冒充 2,882 班次真实数据，未改写 C 历史测量。

静态检查：基准脚本在随机 schema 内回滚，逐行比较返回值和顺序，比较无新增索引、四列索引与 003，预热两次并取 11 次中位数。EXPLAIN 计时不含 Python/浏览器。原基准只应用 001 后比较索引，不是完整 001–003 的整体性能测量；本轮另验证三份迁移的功能兼容。

脚本校验来源、学期、数量和不同教务 ID，并输出 sections 哈希，**没有自动断言与旧哈希相同**。即使未来仍抓到 2,882 行，也不能直接认定是同一份数据。取得 C 原快照后，在专用库运行：

```powershell
python scripts/benchmark_queries.py data/catalog-2026-fall.json --runs 11 --out data/b-review-query-plans.json
```

比较输出 sections_sha256 与 [C 原始记录](query-plans.txt) 的 `489283e82b78191bac1202453af87804fc3be7d5e1c7641a08d80c99dc3b9bed`。不同则另记为新数据；C 原环境 PostgreSQL 16.16，本轮功能环境 17.7，也不能要求耗时逐值相等。

需要 C 提供原快照的可访问位置或合法取得方式，A/D 确认部署与验收环境。此为复现输入限制，没有据此发现应回退 #12/#13 的代码缺陷。
