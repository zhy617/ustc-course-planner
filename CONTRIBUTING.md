# 参与开发

第一次加入，先打开[团队计划](docs/team-plan.md)，按分工找到自己的任务编号、依赖、目标周和验收人。先核对已合入的工作和待验收项，运行测试前请阅读[独立测试库说明](README.md#tests)。对新功能有想法时，先看[产品路线图](docs/roadmap.md)；变动接口或数据库前，查[技术决策和输入输出样例](docs/architecture.md)。

## 文件放在哪里

| 我要提交什么 | 位置与约定 |
|---|---|
| 应用初始化、数据访问、业务规则、页面路由 | 放在 [app/](app)（A 负责）。架构与输入输出见[技术契约](docs/architecture.md)。 |
| 页面与样式 | Jinja2 模板放在 [app/templates/](app/templates)，原生 CSS 放在 [app/static/css/](app/static/css)（A 负责）。 |
| 表结构、约束与索引变更 | 在 [db/migrations/](db/migrations) 增加编号 SQL：`001_initial.sql`（A）、`002_constraints.sql`（B）、`003_indexes.sql`（C）。 |
| 可重复导入的演示数据与出处 | 演示种子见 [demo_seed.py](app/services/demo_seed.py)，真实数据口径见[质量报告](docs/data-quality-report.md)。本地快照放在被忽略的 `data/`，不要提交数据库备份。 |
| 查询基准与执行计划脚本 | 放在 `scripts/`（C 负责），例如 `scripts/benchmark_queries.py` 与 `scripts/explain_bench.sql`。 |
| 自动化测试、约束反例与手算答案 | `pytest` / 接口脚本放在 [tests/](tests)，约束反例 SQL 放在 `tests/sql/`（B 负责），独立核对的输入与期望放在 [tests/fixtures/](tests/fixtures)（D 负责）。 |
| ER 图、数据库设计、查询调优、测试报告、计划 | 维护在 [docs/](docs)。可复用技能放在 [.agents/skills/](.agents/skills)，Issue 和 PR 模板放在 [.github/](.github)。 |

目录中的 .gitkeep 用于让空目录随 Git 分发，提交首份实际文件时即可移除。

## 在 GitHub 上做完第一张卡

1. **认领。** 在仓库的 Issues 里搜索任务编号。已有 Issue 就在其中认领；首次开工用“开发任务”模板新建一条，例如“03 演示种子与手算样例”。写清负责人、验收人、样例和预期结果。任务表集中维护计划，Issue 记录实时进度与阻塞。
2. **开发。** 从最新 main 建一个短分支，例如 `task/03-demo-seeds`。把样例和实现放进同一仓库。卡 03 的第一份成果可以很小：甲只能上 X02、乙只能上 X01，手算结果为“无共同班次”。A、B、C 后续用同一输入做查询、约束与性能验证。
3. **验收。** 开 pull request（PR），关联对应 Issue，写复现步骤、实际结果和希望验收人检查的边界。验收人按样例重跑并记录结果；需要修改就继续向同一分支提交。通过后合入 main 并关闭 Issue。

本地准备期间按团队计划中的编号引用工作即可。仓库上线后，组员从 **Issues → 分配给我** 找下一步；需要验收时直接把对应 PR 发给验收人。

## 与 AI 配合

按任务使用[拆任务](.agents/skills/slice-ticket/SKILL.md)、[审改动](.agents/skills/review-change/SKILL.md)或[换人交接](.agents/skills/handoff-work/SKILL.md)。交接时在 Issue 或 PR 里留下分支、提交号、实测结果和接手后的第一步。交给 AI 的仓库约定见 [AGENTS.md](AGENTS.md)。
