# 技术决策与开发契约

工作台由一个 Flask 应用和一个 PostgreSQL 数据库组成。浏览器请求共享计划，服务端按计划成员和学期班次计算结果。不同窗口通过重新读取已提交状态同步。演示不需要账号、单独的前端构建服务或模型密钥。

[系统模块](system-modules.md) · [请求路径](layered-architecture.md) · [接口清单](api-reference.md) · [数据库约束](db-design.md)

![前端经 Flask 服务和数据访问层读写 PostgreSQL](layered-architecture.svg)

## 从请求找到实现

| 层 | 代码入口 | 变更时先核对 |
| --- | --- | --- |
| 前端 | [Jinja2 页面](../app/templates/plan_detail.html)、[工作台脚本](../app/static/js/planner.js)、[顾问面板](../app/static/js/advisor.js) | 当前成员、筛选范围和单班次操作。切换成员不会复制计划 |
| 服务层 | [Flask 路由](../app/views.py)、[候选计算](../app/services/candidate_service.py)、[规则审计](../app/services/rule_audit_service.py) | 路由处理参数与 HTTP 状态，服务确定班次可选性、冲突原因及每位成员的学分影响 |
| 数据访问层 | [连接与事务](../app/db.py)、[仓储](../app/repositories/)、[批量导入](../app/services/importers.py) | psycopg 3 按请求复用连接。仓储查询与服务内的写入 SQL 共用事务边界 |
| 数据库 | [001 建表](../db/migrations/001_initial.sql)、[002 约束](../db/migrations/002_constraints.sql)、[003 索引](../db/migrations/003_indexes.sql)、[004 课表版本](../db/migrations/004_schedule_version.sql) | PostgreSQL 16+，共 14 张业务及来源表和 1 张迁移表。新增结构使用后续编号迁移 |

## 为什么要区分课程、班次和时段

![课程、班次、培养方案、共享计划与成员的实体关系](er-diagram.svg)

- **课程**以课程号识别。同一门课可以有多个学期班次。培养方案按版本组织课程池和学分要求，成员还可以覆盖门槛。学分归类和报名资格各有依据。
- **班次**以学期、课程号、班号唯一确定。成员锁定的是 `section_id`。两个人各有一个能选的班，仍可能没有交集。
- **时段**保留 `weeks SMALLINT[]` 和 `week_range INT4RANGE`。前者记录实际周次，后者记录起止范围。例如第 1、3 周与第 2、4 周的范围相交，实际周次没有交集。[冲突判定](../app/services/conflict_service.py)要求星期相同、节次相交且实际周次相交。时段缺失需要人工核实。
- **来源和规则**通过来源记录与规则模板追踪。JSONB 保存结构可变的配置，外键和唯一约束保证计划、成员与班次引用一致。完整字段以 [DDL](../db/migrations/) 为准。

## 用一条查询和一次改课核对契约

演示计划中，`GET /api/plans/demo-plan/candidates?course=X` 初始响应包含以下计数。

```json
{
  "counts": { "available": 1, "pending": 0, "blocked": 1 }
}
```

甲已有周一的操作系统原理，因此 X01 受阻，X02 可共同选修。任一成员有硬冲突或明确禁报时班次为 `blocked`。其余班次中，时段或资格依据缺失的进入 `pending`，其余为 `available`。可从 `candidates[].members[]` 查看个人冲突、资格来源和学分归类。

先按[版本协议](api-reference.md#schedule-version)读取乙的课表，以下假设版本为 2。向 `POST /api/plans/demo-plan/locks` 发送下列请求会**替换乙的全部锁课**。页面逐门加入或移除使用另一条 `locks/toggle` 路由。

```json
{"member_id": "B", "expected_version": 2, "section_ids": ["MATH301-01"]}
```

[计划服务](../app/services/plan_service.py)在显式事务中锁定对应的 `shared_plans` 行，核对成员和版本后删除旧锁课、插入新记录并更新计划时间。使用同一加锁路径的并发写入按计划串行执行。若中途插入无效班次导致外键失败，先前的删除也会回滚。

成功后再查 X，乙周二的实变函数挡住了 X02。两人各有一个可选班，共同可选数为零。[集成测试](../tests/test_backend_pg_integration.py)覆盖这一变化、跨周边界、资格缺失和回滚。

## 变更与验收

- 修改规则或导入器时，核对[培养方案规则](rule-modeling.md)、[开课与评课快照](model-2-catalog-review.md)及[学生档案](model-3-student-profile.md)中的来源和键。
- 修改顾问时，使用服务端重新计算的候选限制推荐范围。检查无密钥与云端失败路径，保留用户确认步骤。见 [AI 契约](model-5-ai-contract.md)。
- 修改查询时，先比较所有返回字段和顺序，再比较执行计划。003 为 `section_meetings(section_id)` 增加单列 B-tree，详细取舍见[性能对照](query-optimization.md)。
- 修改数据库结构时，分别验证空库初始化与[旧库升级](upgrade.md)。各负责人的交付证据见[团队计划](team-plan.md)。
