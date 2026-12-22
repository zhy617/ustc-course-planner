# 科大选课助手（USTC Course Planner）

面向中国科学技术大学全校本/硕学生的**个人优先 + 多人共同选课工作台**。系统将教务处真实开课快照（`catalog.ustc.edu.cn`）、评课社区口碑（`icourse.club`）、可扩展培养方案规则库（JSON Schema + 多基线继承）以及免账号便携式学生档案整合到统一 PostgreSQL 关系模型中，在正式选课前回答三个核心问题：

- **学分归类与缺口**：这门课对我（和不同专业的朋友）分别算哪类学分，是否触发外专业/素质课上限？
- **精准冲突与共同班次**：考虑单双周与调休补课周后，哪些具体班次双方都能上，哪些报名资格仍待核实？
- **实时联动与口碑避坑**：朋友新锁定一门课后共同候选如何变化？对应任课教师在评课社区的给分、作业量与吐槽如何？

---

## 技术栈与架构概览

- **后端与界面**：Python 3.12+ / Flask 3.1 / Jinja2 + 原生 CSS & JavaScript（零前端构建依赖）
- **数据库**：PostgreSQL 16+（`psycopg 3`、15 张核心领域表、`JSONB` / `INT4RANGE` / `SMALLINT[]` / `TEXT[]`、显式 ACID 事务与 `SELECT ... FOR UPDATE OF p` 行锁、GIN / GiST / B-Tree 复合索引）
- **数据集成**：教务开课抓取（Model 2A）、评课社区抓取（Model 2B）、多学院培养方案规则模板（Model 1）、免账号便携档案导入导出（Model 3）、DeepSeek AI 选课顾问及本地降级回退（Model 5）

---

## 从零一键复现指南

### 1. 克隆仓库并安装 Python 依赖

```bash
git clone https://github.com/zhy617/ustc-course-planner.git
cd ustc-course-planner

python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. 启动本地 PostgreSQL

使用仓库自带的 `docker-compose.yml` 一键拉起 PostgreSQL 16：

```bash
docker compose up -d
```

默认连接串为 `postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner`（也可通过环境变量 `DATABASE_URL` 或 `.env` 文件覆盖）。

### 3. 初始化数据库迁移与演示数据

按序执行 `db/migrations/001_initial.sql`、`002_constraints.sql`、`003_indexes.sql` 并导入可复现演示计划：

```bash
flask --app app init-db --reset --seed
```

如需单独同步 `rules/ustc/` 下的培养方案规则模板到 PostgreSQL：

```bash
flask --app app sync-rules
```

### 4. 拉取并导入真实教务与评课社区数据（可选，推荐）

```bash
# 4.1 抓取 2026 秋季全量真实教务开课数据（~2,883 个班次）并入库
python scripts/fetch_ustc_catalog.py --semester-id 461 --semester-code 2026-Fall --import-db

# 4.2 抓取对应课程在 icourse.club 的真实评分、标签与精选短评
python scripts/fetch_icourse_reviews.py \
  --catalog data/catalog-2026-fall.json \
  --course-codes COMP6108P,COMP6001P,COMP6002P,DSCI6002P,EIEN6006P,MATH1001,MATH1006,MATH5001P,PHYS1001A,PHYS5001P,022148,CS2502A \
  --max-pages-per-course 3 \
  --out data/reviews-2026-fall.json

# 4.3 通过 Flask CLI 导入评课快照（或在 4.2 中直接加 --import-db）
flask --app app import-reviews data/reviews-2026-fall.json

# 4.4 生成数据质量与评课覆盖率统计报告
python scripts/check_data_quality.py \
  --catalog data/catalog-2026-fall.json \
  --reviews data/reviews-2026-fall.json \
  --markdown-out docs/data-quality-report.md
```

### 5. 启动选课工作台

```bash
flask --app app run --debug
```

浏览器访问 <http://127.0.0.1:5000> 即可进入工作台（若使用 DeepSeek AI 选课顾问，可在 `.env` 中配置 `DEEPSEEK_API_KEY`，未配置时自动使用本地确定性分析引擎）。

---

## 自动化校验与测试命令

```bash
# 1. 校验全部培养方案规则 JSON（继承展开、池引用、正则与字段）
python scripts/validate_rules.py

# 2. 校验 Model 2 教务开课与评课社区样例契约
python scripts/validate_catalog_reviews.py

# 3. 校验 Model 3 学生便携档案与 Model 5 AI 契约
python scripts/validate_student_profile.py
python scripts/validate_ai_contracts.py

# 4. 运行全量单元测试与 PostgreSQL 集成/并发/约束测试
pytest -v

# 5. 独立执行数据库静态约束反例验证与慢查询基准对比（需启动 PostgreSQL）
python scripts/verify_b_constraints.py
python scripts/benchmark_queries.py
```

---

## 仓库目录结构

```text
ustc-course-planner/
├── app/                     # Flask 应用工厂、页面路由、领域服务与 PostgreSQL 仓储层
│   ├── repositories/        # 纯 SQL 数据访问层（plan / catalog / rule）
│   ├── services/            # 事务、冲突判定、学分审计、导入导出与 AI 选课顾问
│   ├── templates/           # Jinja2 页面模板
│   └── static/              # 原生 CSS 与工作台交互 JS
├── db/migrations/           # 编号迁移：001 建表、002 约束与触发器、003 性能索引
├── rules/                   # Model 1 通用培养方案 Schema、起草模板与各学院规则 JSON
├── schemas/                 # Model 2/3/5 标准化 JSON Schema 契约
├── scripts/                 # 教务爬虫、评课爬虫、数据质量核验、契约校验与性能压测脚本
├── tests/                   # 单元测试、PostgreSQL 集成/并发事务测试与约束反例 SQL
└── docs/                    # ER 图、系统模块图、四层架构图、接口清单、调优与质量报告
```

---

## 核心设计文档索引

- **系统架构（3.1–3.3）**：[系统总体模块结构](docs/system-modules.md)（[Mermaid 源码](docs/system-modules.mmd)） · [四层架构与事务路径](docs/layered-architecture.md)（[Mermaid 源码](docs/layered-architecture.mmd)） · [接口清单](docs/api-reference.md)
- **数据库与性能（2.2 & 3.4）**：[ER 图源码](docs/er-diagram.mmd) · [数据库设计与约束论证](docs/db-design.md) · [查询优化与索引对比](docs/query-optimization.md)
- **数据契约与质量（2.1）**：[数据质量核验报告](docs/data-quality-report.md) · [培养方案规则建模](docs/rule-modeling.md) · [Model 2 开课与评课契约](docs/model-2-catalog-review.md) · [Model 3 学生档案](docs/model-3-student-profile.md) · [Model 5 AI 契约](docs/model-5-ai-contract.md)
- **协作规范**：[团队分工与 Git 规范](docs/team-plan.md) · [参与贡献指南](CONTRIBUTING.md) · [规则贡献指南](rules/templates/CONTRIBUTING_RULES.md)
