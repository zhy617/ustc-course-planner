# 中科大通用培养方案与学分规则建模说明（v1.0）

为满足中科大不同学院、本/硕/博各类培养方案高度差异化的学分与修读要求（以及学生自定义替代与覆盖需求），本项目不将专业规则硬编码进表字段，而是抽象为一套**数据驱动、可继承、社区可协作维护的 JSON 规则模型**。

## 1. 设计目标

1. **全校通用，不绑定单一学科**：同一套 Schema (`rules/schema/rule-profile.schema.json`) 同时表达本科（高阶替低阶、通识跨板块）、专硕/学硕（数学必选、专业基础+选修联合学分、Q 后缀素质课上限、跨领域/外专业替代）、博士及特色班。
2. **多基线组合继承 (`extends`)**：全校公共课与一级学科基线抽成 `is_abstract: true` 模板，具体专业文件只写差异与 `rule_overrides`，降低学生提 PR 的维护成本。
3. **自由覆盖与可追溯**：系统加载社区模板后，学生仍可在个人计划中自由覆盖阈值、课程学分与自定义标签（如“外专业课认定为本专业选修”），并可一键导出分享或反哺社区 PR。

## 2. 四大核心组成与原语

- **`meta`**：标识学校、学历层次 (`undergrad / master_acad / master_prof / phd / direct_phd`)、学院、学科与专业代码、适用年级及来源信息。
- **`pools`（5 种选课池选择器）**：
  - `course_list`：显式课程列表（允许新开课 `code: null` 按课名匹配）。
  - `code_regex`：按课程编号正则匹配（如 `".*Q$"` 匹配研究生素质类课程）。
  - `dept_filter`：按开课学院 / 课程类别 / 培养层次动态匹配教务开课库。
  - `manual_tag`：由学生手动标记的课程（如导师签字认可的外专业替代课）。
  - `milestone_list`：专业实践、开题、中期、学术报告等非课堂必修环节。
- **`rules`（5 种可组合约束规则）**：
  - `require_all`：指定池或课程号全部必修。
  - `threshold`：对单个或多个合并池限制学分 (`credits`) 或门数 (`courses`) 的上下限 (`min` / `max`)。
  - `cap_transfer`：将源池按学分/门数上限折算计入目标池（如素质课最多 3 学分、外专业认证最多 2 门），支持标注 `requires_approval`。
  - `at_least_k_of`：子规则列表中至少满足 `k` 条（用于本科通识跨模块覆盖、多方向任选等）。
  - `grade_policy`：加权平均分、单科最低分或 GPA 要求。
- **`equivalents` 与 `substitutions`**：分别表达等价互斥（不重复计学分）与单向替代（如数分 A1/H1 替代数分 B1）。

## 3. PostgreSQL 关系模型映射（供后续数据库落表与 ER 建模参考）

| PostgreSQL 表 | 职责 | 关键字段与特性 |
|---|---|---|
| `rule_templates` | 社区规则模板主表 | `template_id` PK、`extends TEXT[]`、`degree_level` CHECK、`cohort_years INT[]`、`meta JSONB`、`equivalents JSONB`、`substitutions JSONB` |
| `rule_pools` | 模板内课程/环节池 | `(template_id, pool_key)` 唯一、`selector_type` CHECK、`selector_config JSONB` |
| `rule_constraints` | 模板内约束规则 | `(template_id, rule_key)` 唯一、`rule_type` CHECK、`target_pools TEXT[]`（建 GIN 索引）、`metric`、`min_val`、`max_val`、`requires_approval` |
| `member_rule_customizations` | 学生个人自由定制与覆盖 | `(plan_id, member_id)` PK、`template_id` FK、`rule_overrides JSONB`、`course_overrides JSONB`、`completed_courses TEXT[]` |
