# 科大选课助手 · USTC Course Planner

**两个人都能选这门课，为什么却没法一起上？** 在同一张课表里对照两人的空闲时间、报名资格和学分归属，找到能一起上的具体班次。

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)](#start)
[![Flask 3.1](https://img.shields.io/badge/Flask-3.1-17655A)](requirements.txt)
[![PostgreSQL 16+](https://img.shields.io/badge/PostgreSQL-16%2B-336791)](docker-compose.yml)

[本地启动](#start) · [三分钟演示](#demo) · [五分钟答辩与数据库实验](docs/defense.md) · [导入真实数据](#data) · [AI 顾问](#advisor) · [架构与接口](#design) · [测试与性能](#tests) · [升级指南](docs/upgrade.md)

![选课工作台，甲乙将多门课加入计划后，按星期和节次叠加显示双方的课表](docs/screenshots/workbench.png)

*图中为加课后的演示计划。默认样例使用虚构身份和模拟评课，在本地即可体验。*

| 想解决的问题 | 在工作台里看什么 |
| --- | --- |
| 个人选课还差几学分？ | 绑定培养方案，标记已修课程，查看每项要求的学分或门数缺口，核对跨专业认定条件。 |
| 朋友换课后还能同班吗？ | 按实际周次、星期和节次检查冲突。刷新共享计划，分别查看共同可选、待核实和被阻止的班次及原因。 |
| 同一门课的几个班怎么选？ | 对照教师、上课时间和评课来源，用顾问解读当前候选。课表由你手动更改，个人档案可以导入导出。 |

> 本项目用于选课前规划。学校的报名资格、容量和最终学分认定以教务及院系为准。当前共享计划没有成员级鉴权，请在可信本地环境使用。

<a id="start"></a>
## 本地启动

以下步骤默认使用 `main`。如需固定到 v0.2.0，请确认该版本已发布，再进入克隆的仓库执行 `git switch --detach v0.2.0`。已发布版本见 [Releases](https://github.com/zhy617/ustc-course-planner/releases)，版本差异见[更新记录](CHANGELOG.md)。**升级已有数据库**　从 v0.1.0 升级时先按[升级指南](docs/upgrade.md)完成备份与规则同步。从 v0.2.0 切换到本分支时，备份并停止旧进程，确认目标库后运行 `python -m flask --app app init-db`，不要加 `--reset` 或 `--seed`。004 迁移为每名成员初始化独立的课表版本。重启应用并刷新旧页面，外部客户端请按[课表写入协议](docs/api-reference.md#schedule-version)升级。

### 1. 安装依赖

准备 Python 3.12 和 PostgreSQL 16+。可以用 Docker Compose 启动数据库。前端用 Jinja2、CSS 和原生 JavaScript，无需安装 Node.js。

```sh
git clone https://github.com/zhy617/ustc-course-planner.git
cd ustc-course-planner
```

Windows PowerShell（`python` 指向 Python 3.12）

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

macOS / Linux

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 2. 连接专用空库

用仓库的 [Compose 配置](docker-compose.yml) 启动 PostgreSQL 16，等到状态为 `healthy` 再继续。

```sh
docker compose up -d postgres
docker compose ps
```

默认连接为 `postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner`。Compose 会把端口发布到宿主机，请限制外部访问。已有 PostgreSQL 可跳过 Compose，创建专用空库，参照 [.env.example](.env.example) 在根目录的 `.env` 中设置 `DATABASE_URL`。已有的同名环境变量优先。

### 3. 创建演示计划

> [!WARNING]
> **仅限可清空的演示库。** `--seed` 会清空多张业务表。Compose 重启会复用数据卷，日常启动只需执行第二行。

```sh
python -m flask --app app init-db --seed
python -m flask --app app run
```

打开 [选课工作台](http://127.0.0.1:5000/)。首次初始化会导入 8 门课、10 个班次和 4 条模拟评课。若连接失败，先核对库名、端口和服务状态，再访问 [健康检查](http://127.0.0.1:5000/api/health)。

<a id="demo"></a>
## 三分钟演示

1. 在第一个窗口打开[数据科学导论 X](http://127.0.0.1:5000/plans/demo-plan?course=X)。甲周一已有课，只有周二的 **X02** 能一起上。展开「学分与报名依据」，看看同一门课对两人的作用。
2. 在第二个窗口打开[乙的全部课程](http://127.0.0.1:5000/plans/demo-plan?course=ALL&member=B)，确认顶部选中乙。搜索「实变函数」，在 `MATH301-01` 卡片上点击「+ 加入课表」。
3. 刷新第一个窗口。甲只剩 X02，乙只剩 X01，**共同可选从 1 变成 0**。回到乙的窗口点击「已在课表」移除实变函数，再刷新即可恢复。

<details>
<summary>查看第 3 步的冲突结果</summary>

![乙加入实变函数后，数据科学导论的两个班次分别与甲和乙冲突](docs/screenshots/conflict.png)

</details>

<a id="data"></a>
## 导入真实数据（可选）

以下示例抓取 2026 秋季开课表和两门课的公开评课。遵守来源站点的访问规则，保留默认请求间隔。先核对本地报告，再决定是否入库。

```sh
python scripts/fetch_ustc_catalog.py --semester-id 461 --semester-code 2026-Fall
python scripts/fetch_icourse_reviews.py --catalog data/catalog-2026-fall.json --course-codes COMP6108P,DSCI6002P --max-pages-per-course 3 --out data/reviews-2026-fall.json
python scripts/check_data_quality.py --catalog data/catalog-2026-fall.json --reviews data/reviews-2026-fall.json --markdown-out data/quality.md
```

导入会更新同键记录和班次时段。建议使用单独的演示库，或先[备份](docs/upgrade.md)。确认 `DATABASE_URL` 后按顺序执行。

```sh
python -m flask --app app import-catalog data/catalog-2026-fall.json
python -m flask --app app import-reviews data/reviews-2026-fall.json
```

[2026-12-21 质量报告](docs/data-quality-report.md)覆盖 1,398 门课、2,883 个班次，其中 436 个班次缺少可解析时段。**没有发现冲突不代表时间已确认。** 评课只覆盖部分课程和教师，示例的两门课也无法复现报告的全部覆盖率。

<a id="advisor"></a>
## AI 选课顾问

在全部课程页打开「AI 选课顾问」，选择「优先补学分」或「优先看评课」，点击「分析当前班次」。面板默认在本地按当前列表排序，无需密钥。

在刚初始化的[全部课程页](http://127.0.0.1:5000/plans/demo-plan?course=ALL)分析 10 个演示班次，可以看到 **3 个已确认、5 个待核实、2 个已排除**。点分组按钮查看依据。顾问只从已确认组推荐最多 3 个班次。缺少上课时段或资格依据时会提示核实，已知冲突或禁报的班次仍会排除。

<details>
<summary>查看演示计划的分组结果</summary>

![顾问按当前课表分组显示已确认、待核实和已排除班次](docs/screenshots/advisor.png)

</details>

需要云端排序时，在本地 `.env` 设置 `DEEPSEEK_API_KEY` 并重启 Flask。可选的 `DEEPSEEK_MODEL` 和 `DEEPSEEK_BASE_URL` 见[配置样例](.env.example)。勾选「让 DeepSeek 按我的偏好排序」前请征得成员同意。云端请求会发送问题、成员课表、学分缺口及候选和评课摘要，解析规则时还可能发送输入原文。请勿提交密钥或输入敏感信息。

直接调用顾问接口且服务端已有密钥时，可传 `local_only: true` 强制本地分析。云端请求失败或建议包含不可选班次时会回退，调用方可检查 `response.mode` 和 `response.error`。云端排序不会改变分组，建议不会自动加入课表。

<a id="design"></a>
## 架构与接口

[系统总体模块图](docs/system-modules.md) · [四层架构图](docs/layered-architecture.md) · [ER 图](docs/er-diagram.svg) · [22 个 JSON 接口与 6 个页面等入口](docs/api-reference.md)

| 从哪里读起 | 实现与设计 |
| --- | --- |
| 一次锁课怎样提交和回滚 | [架构决策](docs/architecture.md) · [路由](app/views.py) · [领域服务](app/services/) · [数据访问](app/repositories/) |
| 哪些约束由数据库保证 | [数据库设计](docs/db-design.md) · [编号迁移](db/migrations/) · [约束验证](docs/b-verification.md) |
| 如何增加数据源和培养方案 | [规则建模](docs/rule-modeling.md) · [开课与评课](docs/model-2-catalog-review.md) · [学生档案](docs/model-3-student-profile.md) · [AI 契约](docs/model-5-ai-contract.md) |

<a id="tests"></a>
## 测试与性能

先离线检查规则和数据契约。

```sh
python scripts/validate_rules.py
python scripts/validate_catalog_reviews.py
python scripts/validate_student_profile.py
python scripts/validate_ai_contracts.py
```

> [!CAUTION]
> **集成测试会重建 `public` schema。** 请另开终端，激活虚拟环境，将 `DATABASE_URL` 指向已创建、允许清空的独立测试库。以下示例假设沿用本地默认账号，测试库名为 `ustc_planner_test`。

```powershell
# Windows PowerShell
$env:DATABASE_URL = 'postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner_test'
$env:DEEPSEEK_API_KEY = ' '
```

```sh
# macOS / Linux
export DATABASE_URL='postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner_test'
export DEEPSEEK_API_KEY=' '
```

```sh
python -m pytest -q -rs -p no:cacheprovider
python scripts/verify_b_constraints.py
```

检查是否有因数据库不可达而跳过的用例。已抓取教务快照时，可在同一测试库运行[查询基准](docs/query-optimization.md)。

```sh
python scripts/benchmark_queries.py data/catalog-2026-fall.json --mode current --runs 11
```

在 [2026-12-14 的实测](docs/query-plans.txt)中，PostgreSQL 16.16 上首屏 31 个班次的时段查询执行时间中位数由 **0.640 ms 降至 0.130 ms**。这是数据库单条查询的结果。该次优化还将默认工作台读取的 SQL 次数从 19 次降到 12 次，详见[实验条件与对照](docs/query-optimization.md)。

## 覆盖范围与贡献

当前有 9 份可选方案和 3 份继承基线。报名资格依据仍需逐项补充，跨院系、跨年级使用前请核实适用范围。后续方向包括多人共同空档和快照变更追踪，详见[路线图](docs/roadmap.md)。

感谢 [@zhy617](https://github.com/zhy617)、[@jzou0203-eng](https://github.com/jzou0203-eng)、[@mayazhou77](https://github.com/mayazhou77) 和 [@renjinyao0626](https://github.com/renjinyao0626) 的贡献。欢迎参照[团队分工](docs/team-plan.md)、[贡献指南](CONTRIBUTING.md)和[规则模板指南](rules/templates/CONTRIBUTING_RULES.md)提交改进。
