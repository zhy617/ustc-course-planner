# 3.2 分层架构与请求路径

应用由 Flask 提供页面和 JSON 接口，PostgreSQL 持久化业务状态。下图按职责划分四层。向下的箭头表示请求和调用，向上的箭头表示返回值或异常。四层不要求部署四个进程。

![浏览器发出 HTTP 请求，经应用服务层和数据访问层访问 PostgreSQL，结果沿反方向返回。](layered-architecture.svg)

[打开矢量图](layered-architecture.svg) · [查看 Mermaid 源码](layered-architecture.mmd) · [查看数据库实体关系](er-diagram.svg)

| 层 | 职责与实现位置 | 边界 |
| --- | --- | --- |
| 前端 | [Jinja2 模板](../app/templates/plan_detail.html) 由服务端生成 HTML，[浏览器脚本](../app/static/js/planner.js) 处理筛选、交互和 JSON 请求 | 浏览器不持有数据库连接。页面预览不负责提交事务 |
| 应用服务层 | [Flask 路由](../app/views.py) 解析参数并映射响应。[计划服务](../app/services/plan_service.py) 控制改课事务，[候选服务](../app/services/candidate_service.py) 组合冲突和学分判定 | 培养方案是业务规则。数据库负责约束引用完整性，无法代替资格判定 |
| 数据访问层 | [连接与事务工具](../app/db.py) 管理请求内连接和事务上下文。[仓储](../app/repositories/) 按计划、课程、规则组织查询 | 部分写入 SQL 直接位于计划服务及导入服务中，与仓储调用共用同一连接和事务 |
| PostgreSQL | [编号迁移](../db/migrations/) 依次建立基础表、补充约束并增加时段查询索引 | 静态约束拦截非法引用。行锁只覆盖相应事务，不在成员浏览页面期间持有 |

## 一次锁课请求如何提交

1. **请求。** 先[获取课表版本](api-reference.md#schedule-version)，假设返回 2。客户端向 `POST /api/plans/demo-plan/locks` 提交 `{"member_id":"B","expected_version":2,"section_ids":["MATH301-01"]}`。这是替换成员全部锁定班次的接口。课程卡片逐项加退使用另一条 `locks/toggle` 路由。
2. **校验与加锁。** `api_update_locks` 检查请求结构，调用 `update_member_locks`。服务在 `transaction(conn)` 内通过 `get_plan(..., for_update=True)` 锁定对应计划行。同一计划上遵循此路径的写入会依次执行。
3. **写入。** 在同一事务中检查成员及课表版本，版本过期时直接返回 409。匹配后删除原锁定记录、插入新记录，更新课表版本和计划时间。若后续插入违反外键约束，前面的删除和插入一起回滚。
4. **返回。** 成功提交后返回 `locked_section_ids`。外键失败返回 HTTP 400 和 `rolled_back: true`。刷新计划或再次请求候选接口，会按已提交的状态计算。

## 另外两条路径

- **导入。** [命令行入口](../app/__init__.py) 和 HTTP 路由都可以调用[导入服务](../app/services/importers.py)。批量导入无需经过浏览器。
- **顾问。** [顾问服务](../app/services/ai_advisor_service.py) 通过业务层取得候选结果。可选的模型请求从服务端发出，模型不直接连接数据库。

并发与异常路径的可执行证据见[计划集成测试](../tests/test_backend_pg_integration.py)和[数据库约束测试](../tests/test_b_constraints_postgresql.py)。
