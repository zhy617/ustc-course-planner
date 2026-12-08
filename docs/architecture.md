# 技术决策与开发契约

**本期统一使用 Python 3.12、Flask 3.1.x、Jinja2 服务端 HTML、原生 CSS、SQLite 3（Python sqlite3）、原生参数化 SQL，测试用 pytest 与 Flask test client。** 单应用进程服务两个演示窗口，SQLite 文件留在运行机器。选这套组合是为了让四人用同一份种子重建数据库，直接展示 JOIN、约束、事务和查询计划。SQLite 的写操作串行，适合本次演示规模。[Flask 官方数据库示例](https://flask.palletsprojects.com/en/stable/tutorial/database/)

卡 01 由 A 在 Python 3.12 环境锁定首次验证通过的依赖补丁版本并记录运行时 SQLite 版本，D 负责在干净环境复现验证。后续换栈或结构变更通过 PR 写清理由、影响与迁移步骤。

## 模块与交接面

| 实现位置 | 负责人 | 接收与返回 |
|---|---|---|
| `db/migrations/001_initial.sql`、`app/db.py`、`app/catalog.py`、`app/planning.py` | A | 按序执行带版本 SQL，每个连接启用外键；完成规则/冲突查询与单事务改课回滚 |
| `app/views.py`、`app/templates`、`app/static/css` | A | `GET /plans/<id>` 展示查询结果；`POST` 表单更新成员锁定班后重定向回计划，刷新重新读取 |
| `docs/er-diagram.mmd`、`docs/db-design.md`、`db/migrations/002_constraints.sql`、`tests/sql/` | B | 维护概念/逻辑模型与范式论证；补全主键/外键/`CHECK`/`UNIQUE` 约束并提交约束反例验证 SQL |
| `scripts/gen_bench_data.py`、`db/migrations/003_indexes.sql`、`scripts/explain_bench.sql`、`docs/query-optimization.md` | C | 生成千级压测数据；设计复合/部分索引并产出慢查询改写与 `EXPLAIN QUERY PLAN` 优化对比 |
| `db/seeds/`、`docs/data-sources.md`、`tests/fixtures/`、`tests/test_api_curl.sh`、`docs/test-report.md` | D | 维护两专业演示种子、出处说明与手算期望；执行接口与回归验收并记录复现结果 |

数据库连接由统一入口创建，每次连接执行 `PRAGMA foreign_keys = ON`，并在集成测试验证非法班次引用失败。[SQLite 外键说明](https://www.sqlite.org/foreignkeys.html)

## 首期就确定的数据关系

- 课程用稳定课程号；班次业务键为（学期、课程号、班号），锁课与查询结果引用班次 ID。一个班次可有多段上课时间，每段保留实际周集合、星期及起止节次。
- 专业和入学年级关联培养方案版本；版本与课程通过模块归类关联。报名限制另存状态及依据。显示结论时带来源引用，可区分未收录、已确认允许和已确认禁止。
- 计划属于学期，通过成员表关联演示身份与方案版本。锁定记录对（计划成员、班次）唯一；写入时核对班次所属学期及成员所属计划。按成员集合运算，首版种子放两人即可。
- 来源记录保存标识、出处、适用范围与核对日期。新版本的归类可并存；导入时保留被旧计划引用的版本。

## 第一条并行开发契约

以团队计划中的 X01、X02 为固定样例。A 的查询函数 `list_candidates(plan_id)` 按班次返回结构化行，B 的模板用相同形状的固定数据先行开发。例如 X02 的行：

```json
{"section_id":"X02","status":"available","members":[{"member_id":"A","credit_module":"专业选修","credit_source":"plan-A","eligibility":"allowed","eligibility_source":"rule-A","conflicts":[]},{"member_id":"B","credit_module":"自由选修","credit_source":"plan-B","eligibility":"allowed","eligibility_source":"rule-B","conflicts":[]}]}
```

任一成员有冲突或明确禁报，班次状态为 blocked；其余情况下有未知资格时为 pending，否则为 available。学分归类缺失时该字段为空并标注待核实。前端按状态分组，保留成员级原因。节次与周次均含端点。规划后续备选、空档和偏好排序时复用这套时段判定。

后续数据库结构变更增加编号迁移，测试空库重建和上一版样例升级；首期只实现路线图本期条目所需的表。
