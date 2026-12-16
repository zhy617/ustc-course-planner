# B 任务核对清单

复核日期：2026-12-14。基线：`37285211d00d236cebd21b74fb168c0281e2e406`。
负责人 B（邹京，按 Model 4 标注）；设计审查 A，约束复现 D。

| 任务 | 交付与证据 | 当前状态 |
|---|---|---|
| 02 ER 与范式论证 | er-diagram.mmd/png/svg、db-design.md | 实现完成，待 A 审查 |
| 05 约束迁移 | 002_constraints.sql，复用 app.db.run_migrations 的事务 | 实现完成，待 D 复跑 |
| 05 反例与自动测试 | tests/sql/test_constraints.sql、tests/test_b_constraints_postgresql.py、scripts/verify_b_constraints.py | 见 b-verification.md 的实际结果 |
| 数据库个人章节 | b-report-draft.md | 草稿完成，姓名/学号及最终叙述由本人核对 |
| 10 AI 协作记录 | b-handoff.md、b-verification.md 与两个实际 PR | 本次自查有记录，团队审查和协作复盘待补 |
| 审核 A 的表与接口 | 核对 001、锁课写入、导入时段和统一迁移事务 | 已完成当前基线兼容性检查 |
| 审核 C 的索引与查询 | 等待 003_indexes.sql 与优化报告 | 尚无对应交付，待 C 提交 |
| 2–3 个独立分支 PR | task/02-b-db-design、task/05-b-db-constraints | 发布结果见 GitHub；合并不等同于本机测试通过 |

具体验收样例：2026-Fall 计划可以锁同学期 X01；锁 2027-Spring 班次报外键错误 23503；重复锁班报唯一性错误 23505。X02 的第 1–8 周与第 9 周忙碌不冲突，与第 8 周忙碌冲突。

能推翻“实现完成”的反例：父计划或班次改学期绕过锁课一致性；周集合含 NULL/0/31 被接受；升级失败留下半套表或 002 版本；替换锁课失败丢失原记录。自动测试覆盖这些数据库边界。

任务关闭前仍需：A 审查并合入两个 PR，D 在团队环境复现；本人补学号与真实审查记录。旧规划文档的 SQLite 口径需团队统一为实际采用的 PostgreSQL。
