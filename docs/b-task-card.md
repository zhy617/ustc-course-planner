# B 任务核对清单

复核日期：2026-12-17。实测基线：`5d87a97ada96e673dce376d487ff549e45b7b49b`。
负责人 B（邹京，学号 SA26218218，已由本人确认）；设计审查 A，约束复现 D。本轮任务：[Issue #14](https://github.com/zhy617/ustc-course-planner/issues/14)。

| 任务 | 交付与证据 | 当前状态 |
|---|---|---|
| 02 ER 与范式论证 | er-diagram.mmd/png/svg、db-design.md；[PR #10](https://github.com/zhy617/ustc-course-planner/pull/10) | 12/15 A 批准并合并，Issue #8 已关闭 |
| 05 约束迁移 | 002_constraints.sql，复用 app.db.run_migrations 的事务；[PR #11](https://github.com/zhy617/ustc-course-planner/pull/11) | 12/15 A 批准并合并，Issue #9 已关闭；D 独立复跑尚无可引用记录 |
| 05 反例与自动测试 | tests/sql/test_constraints.sql、tests/test_b_constraints_postgresql.py、scripts/verify_b_constraints.py | 见 b-verification.md 的实际结果 |
| 数据库个人章节 | b-report-draft.md | 技术正文、事实记录及已确认姓名/学号已补齐；最终第一人称叙述由本人通读 |
| 10 AI 协作记录 | b-review-c.md、b-handoff.md、b-verification.md | 已补 A 实际批准、C 改动及本轮 AI 辅助复核，待本轮 PR 验收 |
| 审核 A 的表与接口 | 核对 001、锁课写入、导入时段和统一迁移事务 | 当前合并基线 49 项测试通过 |
| 审核 C 的索引与查询 | 003、查询与基准脚本；[复核记录](b-review-c.md) | 结构、语义及回归复核完成；真实快照性能数字未独立重现 |
| 2–3 个独立分支 PR | task/02-b-db-design、task/05-b-db-constraints、task/10-b-review-handoff | 前两个已合并，第三个为本轮复核交接；状态以 GitHub 为准 |

具体验收样例：2026-Fall 计划可以锁同学期 X01；锁 2027-Spring 班次报外键错误 23503；重复锁班报唯一性错误 23505。X02 的第 1–8 周与第 9 周忙碌不冲突，与第 8 周忙碌冲突。

能推翻“实现完成”的反例：父计划或班次改学期绕过锁课一致性；周集合含 NULL/0/31 被接受；升级失败留下半套表或 002 版本；替换锁课失败丢失原记录。自动测试覆盖这些数据库边界。

剩余事项：A 审查本轮复核交接 PR；D 在团队专用测试库独立复跑并留实测记录；B 本人通读个人表述。C 如需原性能数字独立复测，应提供原快照的可访问位置或取得方式，本轮官方接口返回 HTTP 401。旧规划文档的 SQLite 口径仍需 A 协调统一为实际 PostgreSQL；本轮以已合并的 001–003 和应用为准。

前两个 Issue 关闭与代码合并已有证据，但不自动证明 D 验收、真实双窗口演示或真实数据升级已完成。
