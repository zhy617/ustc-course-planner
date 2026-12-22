# B 交接单

应用基线：`5ce1511e15f3cdb91ff94150ab125f44fc7efd84`；收尾复核日期 2026-12-22。
本轮分支：`task/b-final-db-review`，增加 SQLSTATE 判断回归测试，更新设计说明、清单和证据。应用与迁移 SQL 未改动，个人报告不上传。交付提交号见本分支 PR 的 Commits。

原设计分支 `task/02-b-db-design` 的 [PR #10](https://github.com/zhy617/ustc-course-planner/pull/10) 已由 A 于 12/15 批准合并，原始提交 `7b3d19ae92ce7e992355f1debabdba077445e953`，合并提交 `18db00a253d3c97816ea7a0e16bf283ea15c86fc`。
原实现分支 `task/05-b-db-constraints` 的 [PR #11](https://github.com/zhy617/ustc-course-planner/pull/11) 同日批准合并，原始提交 `1104e89a4044f0d40ccc56bdea4eb3188329ea33`，合并提交 `04e340501759420e702bb2129017da78e643cc90`。

## 交付

设计 PR 包含 15 张表的 ER 图源及 PNG/SVG、键/关系/范式和业务约束说明。
实现交付包含 002 迁移、SQL 反例、独立验证器、自动测试、清单和实测记录。个人报告不再作为仓库交付物。PR #15 已由 A 于 12/17 批准合并（`0200652bf33a268c42e91c340d8067db2d16ca80`），主分支已移除个人报告。

C 的 #12 已加入 003，#13 已调整迁移期望。A 的 #17 兼容 PostgreSQL 18 起 RESTRICT 的错误码变化。本轮用 6 个参数用例检查旧/新码可接受、错码和意外成功不可接受、子表 FK 仍严格匹配。历史查询复核见 [b-review-c.md](b-review-c.md)，本轮见 [b-final-review.md](b-final-review.md)。

12/14 上传前对照新 main 检查到统一迁移入口已由 A 实现，因此去掉旧本机版本 002 中的 BEGIN/COMMIT，交由 app.db.run_migrations 管理事务。新增“003 失败时 001/002 整批回滚”测试，防止迁移意外提交调用方事务。该断言在当前基线仍保留并通过。

## 接口与迁移

- 锁课新增自动派生 semester；A 现有 INSERT 显式列出三个字段，因此保持兼容。
- 日期/周次导入生成 min/max 的闭区间，符合 002 对实际周集合与包络的检查。
- 通过 `python -m flask --app app init-db` 按序迁移 001、002、003；无新增文件时再次执行应不重复运行。003 是普通索引，创建期间会阻塞 section_meetings 写入。
- 直接用 psql 执行 002 时加 `-X -v ON_ERROR_STOP=1 --single-transaction`，先执行 001；不要逐语句提交。
- 非法旧数据升级失败会整体回滚；由来源负责人核对并修正，不静默删数据。
- 课程池/继承仍依赖现有 JSON 契约验证；002 不把时间冲突变成一律禁止写入的数据库规则。

## 验证与接手

在包含本分支变更的检出目录中，使用 Python 3.12，执行：

```powershell
python -m pip install -r requirements.txt
$env:DATABASE_URL='postgresql://测试用户:密码@localhost:5432/专用测试库'
$env:DEEPSEEK_API_KEY=' '
python -m pytest tests -q -p no:cacheprovider
python scripts/verify_b_constraints.py
```

原有集成测试会重建 public schema，必须使用可清空的专用测试库；B 测试只创建随机 schema。本轮 Python 3.12.10 / PostgreSQL 17.7 实测：**61 passed in 20.19s，无失败、无跳过**；验证器输出 **ALL B CONSTRAINT CHECKS PASSED**。本机暂时未启动数据库时的 12 skipped 已作废，以启动后重跑结果为准。详见 [b-verification.md](b-verification.md)。

C 索引与查询复核已完成；其真实 2,882 班次快照未取得，12/17 官方抓取返回 HTTP 401，原性能数字未独立重现。本轮未重试。D 新开 #23/#24/#25，尚未合并；其数据库测试有跳过项，仍待独立复跑。真实来源数据验收和浏览器双窗口演示未由本轮代签。

**接手后的第一步：A 核对本轮复核结论和证据后合并；D 在团队专用测试库复跑并留下提交号、命令、实际结果及跳过数。C 提供原快照后，再核对哈希并补同数据性能复测，在此之前保留“未独立重现”的结论。**
