# B：数据库设计与约束论证

复核基线：`5ce1511e15f3cdb91ff94150ab125f44fc7efd84`。任务卡 02、05；原设计在 PR #10 合并，约束在 PR #11 合并。此后 001/002 未修改，003 仅增加查询索引，15 张表的 ER 图仍与当前结构一致。

## 1. 选型与范围

实际 `001_initial.sql` 和 `docs/model-4-postgresql.md` 已采用 PostgreSQL（数组、JSONB、INT4RANGE、BIGSERIAL）；`architecture.md`、`team-plan.md` 仍保留 SQLite 旧口径。本交付以实际 DDL 为准，不能使用 SQLite 执行。当前实现分层和接口参见 [分层架构](layered-architecture.md)及[接口清单](api-reference.md)，旧规划口径由 A 在总报告合稿时统一。`app/db.py` 提供 PostgreSQL 连接与事务化迁移入口，B 的迁移复用该入口。

模型共 **15 张表（14 张业务/溯源表 + 1 张迁移表）**，不能沿用旧文档的“13 张表”计数。ER 源为 `er-diagram.mmd`，导出为同名 PNG/SVG。图中 `||` 表示恰好一个，`o|`/`|o` 表示可空的零或一个，`o{` 表示零到多个；字段只展示关键键和时间字段，完整定义以 DDL 为准。

## 2. 实体、候选键与关系

| 表 | 主键 / 业务候选键 | 关系与删除策略 |
|---|---|---|
| schema_migrations | filename | 已执行迁移账本，002 仅在事务成功时记账 |
| source_records | source_id | 一来源可被多个方案、班次、评课和资格规则引用；删除后引用 SET NULL |
| rule_templates | template_id | 方案版本 ID；1:N 课程池、规则、资格；被成员引用时 RESTRICT |
| rule_pools | pool_id；(template_id,pool_key) | 方案删除时 CASCADE |
| rule_constraints | constraint_id；(template_id,rule_key) | 方案删除时 CASCADE |
| courses | course_code | 1:N 班次、评课、资格；有班次时禁止删课 |
| sections | section_id；(semester,course_code,section_no) | 课程 1:N 班次；班次 1:N 时段、资格、锁课；被锁定时 RESTRICT |
| section_meetings | meeting_id | 具体时间段；删除班次时 CASCADE |
| course_reviews | review_id；(course_code,instructor_name) | 课程教师组合的评课快照 |
| eligibility_rules | rule_id | 方案与课程关联；section_id 可空代表课程级规则；002 保证班次归属同一课程 |
| shared_plans | plan_id | 一个学期的共享计划；目标课程可空；计划 1:N 成员 |
| plan_members | (plan_id,member_id) | 成员 ID 只在计划内部唯一；方案可空表示未确定 |
| member_completed_courses | record_id；(plan_id,member_id,course_code) | 复合外键成员；历史课程刻意不引用当前 courses |
| member_locked_sections | lock_id；(plan_id,member_id,section_id) | 复合外键成员；引用真实班次；002 增加派生 semester |
| member_busy_slots | slot_id | 成员 1:N 忙碌时间段；hard 区分硬占用和软提醒 |

`template_id` 是当前版本身份的载体；现有表没有独立“专业实体”和不可变版本号列，因此不能声称数据库已经强制版本不可变。课程与培养模块通过 `rule_pools.selector_type/selector_config`（课程列表、正则等）以及 `rule_constraints.target_pools` 解释绑定；**不是一张已经有外键的 template-course 关联表**。选择器和继承的合法性依赖现有规则验证器；以后如需数据库强约束，另行迁移规范化关联表。

## 3. 范式与冗余

课程号决定名称、学分等课程属性；班次 ID 和（学期、课程号、班号）分别决定班次属性。课程与班次分离，消除同一课程多个班次重复存储课程资料造成的更新异常。时间段分表避免 meeting1/meeting2 重复列。成员采用复合键，已修课、锁课和忙碌时段分别分解，避免多个多值关系相乘。

上述核心标量关系按已声明函数依赖满足 3NF，很多满足 BCNF；不能因此宣称整个物理模式严格满足 1NF/BCNF。数组与 JSONB 是有意保留的复合值：教师集合、周集合、规则 DSL、个人覆盖配置仍由契约验证器检查内部结构。

两项显式冗余：

1. `weeks` 保存实际周集合，`week_range` 保存最小包络。002 强制后者等于 `[min(weeks), max(weeks)+1)`。应用的 `conflict_service.check_meeting_overlap` 在 Python 中取实际周集合交集；SQL 验证样例使用数组 `&&` 运算符。二者都不能仅以包络重叠判断单双周冲突。
2. 锁课新增 `semester`，依赖 `plan_id`，属于有意反规范化。触发器从计划派生，两个复合外键分别关联计划与班次，防止跨学期记录以及父表改学期造成失配。支持外键的三个 UNIQUE 是完整性需要，不替代 C 的索引调优。

## 4. 静态约束与业务状态

| 不变式 | 实现 | 典型反例 |
|---|---|---|
| 实体唯一、必填字段 | 001 PK / NOT NULL | 重复课程、空班次 ID |
| 引用有效、成员属于计划 | 001 FK，成员用复合 FK | 不存在班次、错误成员 |
| 同成员不能重复锁同班 | 001 UNIQUE | 同一三元组重复插入 |
| 星期 1..7，节次 1..13 且开始≤结束 | 001 CHECK | 星期 8、结束小于开始 |
| 实际周集合一维、非空、无空元素/重复，周数 1..30 | 002 CHECK + immutable SQL 函数 | 0、31、NULL、二维数组 |
| 范围恰为实际周最小包络 | 002 CHECK | 实际周 1..8 却写范围 1..9 |
| 锁课与计划同学期 | 002 派生列 + 复合 FK | 秋季计划锁春季班，或修改被引用父行学期 |
| 班次级资格规则的课程正确 | 002 复合 FK | X 班次绑定 Y 课程 |
| 学分非负/正值、分数区间等 | 001 CHECK | 负学分、评分超 10 |

周次 1..30 与现有 catalog/student-profile JSON Schema 一致，未擅自采用 20/25 周上限。合法稀疏周和乱序数组可接受，数组下标固定从 1 开始。插入与更新均检查。课程级资格 `section_id=NULL` 合法；复合 FK 的 MATCH SIMPLE 不会把“未细化到班次”误判为错误。

候选时间冲突、未知资格、学分缺口和软偏好属于查询时的业务状态，允许数据库保存并由 A 解释为 blocked/pending 等。002 **不禁止两门已锁课发生时间冲突**：当前契约没有确定其应当拒绝写入，而且单独给锁表加检查无法覆盖时段修改和并发竞态。是否强制拒绝须 A/D 明确验收口径后另立迁移。

## 5. 迁移与兼容性

当前按序执行 001、002、003；迁移入口根据 `schema_migrations.filename` 跳过已执行文件。002 不包含 BEGIN/COMMIT，由 `app.db.run_migrations` 的事务统一执行；也可使用 `psql -X -v ON_ERROR_STOP=1 --single-transaction -f db/migrations/002_constraints.sql` 手动执行（先应用 001）。不要把文件逐语句自动提交。它不是可无限重复执行的初始化脚本，重复运行会报错并回滚。003 对 `section_meetings(section_id)` 增加普通 B-tree 索引，不增加实体、关系或业务唯一性约束；建索引期间会阻塞该表写入。

空库可直接升级；旧库先给锁课回填计划学期，再添加 NOT NULL 与复合 FK，已有非法周次、跨学期锁课或错课程资格会使**整个迁移失败**，保留原数据和迁移版本。由数据负责人核对后修正，不能为通过迁移静默删除数据。

原 `INSERT ... (plan_id,member_id,section_id)` 无需修改；新列由触发器派生，传入的 semester 也会被规范化为计划学期。所有写入都应显式列名；新增列会影响 `INSERT ... VALUES` 无列名写法及 `SELECT *` 位置解包，A/D/C 合入前需检查。已经被引用的班次或计划不能单独改学期，需先在显式事务中调整相关锁课。

核心“先删除旧锁课，再插入新锁课”仍由 A 包在一个事务中。原生外键会参与并发锁协调，避免仅靠 SELECT 判断产生检查与写入之间的竞态。002 不负责 A 的两窗口刷新或事务入口实现。

## 6. 验证与复现

推荐在有 CREATE SCHEMA 权限的专用测试数据库执行：

```bash
python -m pip install 'psycopg[binary]>=3.2,<4'
# 设置 DATABASE_URL（含测试库连接信息，不要把凭据提交到仓库）
python scripts/verify_b_constraints.py
```

验证器每次创建随机 schema，先测空库，再测旧脏数据拒绝、修正后升级；最后仅清理本次创建的 schema。缺数据库时直接失败，不以 skip 冒充通过。SQL 文件包含成功样例、29 个预期失败断言，及第 8/9 周边界、半途失败回滚和成员级联删除检查；数据整体 ROLLBACK。也可在已初始化的专用空库使用 `psql -X -v ON_ERROR_STOP=1 -f tests/sql/test_constraints.sql`。

PR #17 已兼容 PostgreSQL 18 起 RESTRICT 外键违规的 SQLSTATE 变化：四项父表更新/删除断言接受 `23503` 或 `23001`，子表非法引用仍只接受 `23503`；唯一冲突为 `23505`，CHECK 违规为 `23514`。允许两个精确错误码不等于允许任意异常。本轮补充自动测试，验证错误码不符和意外成功都必须失败。注入 `23001` 仅验证判断逻辑，不代表实际运行过 PostgreSQL 18/19。

实际环境、命令、结果和限制详见 `b-verification.md`。
