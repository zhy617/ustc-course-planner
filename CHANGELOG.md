# 更新记录

## v0.2.0 · 共同选课与分组建议

以下内容相对 [v0.1.0](https://github.com/zhy617/ustc-course-planner/releases/tag/v0.1.0) 整理。已有数据库请先阅读[升级指南](docs/upgrade.md)，同步培养方案时保留原计划。

### 选课工作台

- 修正共同选课的冲突和资格提示，以及修改学分门槛后的重新计算。[#18](https://github.com/zhy617/ustc-course-planner/pull/18)
- 在工作台内按当前候选比较可补学分和评课，可选用 DeepSeek 对已确认班次排序。云端不可用或排序无效时回退到本地分析。[#19](https://github.com/zhy617/ustc-course-planner/pull/19)
- 顾问将班次分为已确认、待核实和已排除三组，逐项显示依据。优先推荐只从已确认组中选取，最多三项。接口新增 `response.groups`，已有调用方可继续使用 `response.recommendations`。[#28](https://github.com/zhy617/ustc-course-planner/pull/28)

### 规则与数据

- 新增数学、物理、软件工程研究生方案和计算机、物理本科方案，以及本科公共基线。默认可选方案由 4 份增至 9 份。[#24](https://github.com/zhy617/ustc-course-planner/pull/24)
- 新增评课社区快照抓取、数据质量统计及[覆盖率报告](docs/data-quality-report.md)。支持按课程核对教师匹配和缺失时段。[#23](https://github.com/zhy617/ustc-course-planner/pull/23) · [#25](https://github.com/zhy617/ustc-course-planner/pull/25)

### 验证与文档

- 增加[系统模块图](docs/system-modules.md)、[分层架构图](docs/layered-architecture.md)和[接口清单](docs/api-reference.md)，补充双窗口演示、备份和回退流程。
- 补充数据库约束反例校验器的回归测试和[复核记录](docs/b-final-review.md)。本轮没有新增数据库迁移。
- [查询基准](docs/query-optimization.md)默认使用 `--mode current` 复测指定的 2026 秋季快照。要与历史样本严格对齐，请显式传入 `--mode baseline` 及原快照。

## [v0.1.0](https://github.com/zhy617/ustc-course-planner/releases/tag/v0.1.0) · 2026-12-18

首个公开版本。提供 PostgreSQL 建库与演示计划、跨专业共同选课、冲突与学分核对、学生档案导入导出，以及开课、评课与 AI 相关数据契约。
