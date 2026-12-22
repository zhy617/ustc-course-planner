# B 任务核对清单

本轮复核：2026-12-22。应用基线：`5ce1511e15f3cdb91ff94150ab125f44fc7efd84`；加上本分支的 SQLSTATE 判断回归测试。负责人 B；设计审查 A，约束独立复现 D。任务 02、05、10 已分别随 PR #10、#11、#15 合并，Issue #8、#9、#14 均已关闭。

| 任务 | 交付与证据 | 当前状态 |
|---|---|---|
| 02 ER 与范式论证 | er-diagram.mmd/png/svg、db-design.md；[PR #10](https://github.com/zhy617/ustc-course-planner/pull/10) | 12/15 A 批准并合并，Issue #8 已关闭 |
| 05 约束迁移 | 002_constraints.sql，复用 app.db.run_migrations 的事务；[PR #11](https://github.com/zhy617/ustc-course-planner/pull/11) | 12/15 A 批准并合并，Issue #9 已关闭；D 独立复跑尚无可引用记录 |
| 05 反例与自动测试 | tests/sql/test_constraints.sql、tests/test_b_constraints_postgresql.py、scripts/verify_b_constraints.py | 见 b-verification.md 的实际结果 |
| 数据库个人章节 | 单独交给组长合稿，不在仓库保存 | 不作为本 PR 的仓库交付物 |
| 10 AI 协作记录 | b-review-c.md、b-handoff.md、b-verification.md | PR #15 已由 A 批准并于 12/17 合并；本轮追加收尾记录 |
| 审核 A 的表与接口 | 核对 001–003、锁课写入、JSONB 规则调整和统一迁移事务 | 最新基线原有 55 项通过；补充 6 个错误码判断用例后 61 项通过 |
| 审核 C 的索引与查询 | 003、查询与基准脚本；[复核记录](b-review-c.md) | 结构、语义及回归复核完成；真实快照性能数字未独立重现 |
| 2–3 个独立分支 PR | PR #10、#11、#15 | 三个均已合并，达到原计划要求 |
| PostgreSQL 版本兼容收尾 | PR #17 与本轮 6 个 SQLSTATE 判断用例 | 四项 RESTRICT 接受 23503/23001；其他错误和意外成功仍拒绝 |
| ER 图与设计说明复核 | db-design.md、er-diagram.mmd/png/svg | 001–003 未改动，15 表关系保持一致；已更新迁移与错误码说明 |

具体验收样例：2026-Fall 计划可以锁同学期 X01；锁 2027-Spring 班次报外键错误 23503；重复锁班报唯一性错误 23505。X02 的第 1–8 周与第 9 周忙碌不冲突，与第 8 周忙碌冲突。

能推翻“实现完成”的反例：父计划或班次改学期绕过锁课一致性；周集合含 NULL/0/31 被接受；升级失败留下半套表或 002 版本；替换锁课失败丢失原记录。自动测试覆盖这些数据库边界。

本轮可交付项已完成，待 A 审查本轮收尾 PR。D 的独立数据库验收仍需实测记录；D 新开 #23/#24/#25 尚未合并，其公开测试结果带有数据库跳过项，不等于数据库验收。C 原始 2,882 班次性能数据未独立复现（12/17 抓取曾返回 HTTP 401，本轮未重试）；D 新报告的 2,883 班次不能当成同一快照。旧规划 SQLite 口径需 A 协调统一；本轮以 001–003 和实际应用为准。

所有 B 原定 Issue 关闭与代码合并已有证据，但不自动证明 D 验收、真实双窗口演示或真实数据升级已完成。最新整体进度与证据见 [收尾复核](b-final-review.md)。
