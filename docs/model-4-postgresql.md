# Model 4：PostgreSQL 关系存储、约束与事务模型（v1.0）

Model 4 将前置三大 JSON 契约（**Model 1 培养规则**、**Model 2 教务开课与评课**、**Model 3 学生个人档案**）统一映射为规范化的 **PostgreSQL 关系数据库模型**，并明确静态约束、索引规划、核心 SQL 查询口径与 ACID 事务边界。

> 对应 DDL 文件：`db/migrations/001_initial.sql`  
> 对应课程实验报告提纲：第 2.1（PG 选型与 `JSONB` 折中）、2.2（ER 图与静态/瞬时约束论证）、3.4（表结构/范式/索引方案）、4.2（事务边界与并发回滚）。

---

## 1. 概念与逻辑 ER 模型（4 大领域、13 张核心业务表）

```mermaid
erDiagram
    source_records ||--o{ rule_templates : "traces"
    source_records ||--o{ sections : "traces"
    source_records ||--o{ course_reviews : "traces"
    source_records ||--o{ eligibility_rules : "traces"

    rule_templates ||--o{ rule_pools : "defines"
    rule_templates ||--o{ rule_constraints : "enforces"
    rule_templates ||--o{ eligibility_rules : "applies_to"
    rule_templates ||--o{ plan_members : "bound_by"

    courses ||--o{ sections : "offered_as"
    courses ||--o{ course_reviews : "reviewed_in"
    courses ||--o{ eligibility_rules : "governs"
    courses ||--o{ shared_plans : "targets"

    sections ||--o{ section_meetings : "scheduled_at"
    sections ||--o{ eligibility_rules : "overrides_for"
    sections ||--o{ member_locked_sections : "locked_in"

    shared_plans ||--o{ plan_members : "contains"
    plan_members ||--o{ member_completed_courses : "completed"
    plan_members ||--o{ member_locked_sections : "locks"
    plan_members ||--o{ member_busy_slots : "blocks"
```

---

## 2. 范式权衡与 PostgreSQL 特性选型（对应报告 2.1 & 3.4）

1. **核心关系满足 3NF / BCNF**：
   - 课程（`courses`）与学期班次（`sections`）分离为 `1:N`，避免同一门课多个班次重复存储学分与开课院系；
   - 班次与上课时段（`section_meetings`）分离为 `1:N`，自然表达一门课每周上两次或调休补课多段时段；
   - 共享计划（`shared_plans`）通过 `plan_members` 支持任意人数（2 人同修、小组共同空档），避免硬编码 `member_a` / `member_b` 列。
2. **PostgreSQL 原生扩展类型折中处理半结构化与集合数据**：
   - **`SMALLINT[]` + `INT4RANGE`**（`section_meetings.weeks` / `week_range`、`member_busy_slots`）：精准表达单双周与调休补课周（如 `[1,2,3,4,5,7..15]`），并可在 SQL 层直接利用数组重叠算子 `&&` 与范围重叠算子 `&&` 做冲突过滤，同时为后续 `GIN` / `GiST` 索引留出物理优化空间。
   - **`TEXT[]`**（`rule_constraints.target_pools`、`sections.instructors`、`sections.target_admin_classes`）：避免低基数标签多对多连表爆炸。
   - **`JSONB`**（`course_reviews.student_comments`、`rule_pools.selector_config`、`plan_members.rule_overrides / course_overrides / preferences`）：存放非定长学生评语列表、异构规则选择器与个人微调补丁，兼顾关系强一致性与社区规则的无限扩展性。
3. **刻意的弱外键取舍（重要建模说明）**：
   - `member_completed_courses.course_code` **不强制外键引用 `courses(course_code)`**。原因：学生两年前已修过的历史课程可能在本学期教务开课快照中未开课；强外键会导致合法历史成绩单导入失败。相反，`member_locked_sections.section_id` 必须强外键引用本学期 `sections(section_id)`，保证锁课对象真实存在。

---

## 3. 数据库静态约束 vs. 业务瞬时约束（对应报告 2.2）

| 约束类别 | 归属层 | 本项目具体示例 |
|---|---|---|
| **数据库静态约束**（强不变式，永不允许违反） | PostgreSQL DDL (`PK / FK / UNIQUE / CHECK`) | `weekday BETWEEN 1 AND 7`、`end_period BETWEEN start_period AND 13`、`NOT isempty(week_range)`、`icourse_score BETWEEN 0 AND 10`、`UNIQUE (plan_id, member_id, section_id)` 防重复锁班、外键防锁定不存在班次 |
| **业务瞬时约束**（允许临时存在并由系统解释原因） | 应用服务层 + SQL 实时判定 | 候选班次与已锁课表的时间冲突（应展示为 `blocked` 并说明冲突周次，而不是禁止查看）；报名资格未知（展示为 `pending` 待核实）；早八/跨校区软偏好提醒；学分尚未修满 23 学分（`in_progress`） |

> 协作分工衔接：**B（邹京）**将在 `db/migrations/002_constraints.sql` 与 `tests/sql/test_constraints.sql` 中补充进阶约束与 `psql` 反例验证（如禁止同一成员两门已锁课本身互相冲突的校验策略或跨学期锁课触发器）。

---

## 4. 索引规划（预留给 C 同学在 `003_indexes.sql` 做调优对照）

| 查询场景 | 规划索引 | 索引类型 | 预期优化效果 |
|---|---|---|---|
| 按学期与课程号筛选班次 | `sections (semester, course_code, section_no)` | B-tree 复合索引 | 避免 2,886+ 班次下全表 `Seq Scan` |
| 批量读取班次时段并做周次冲突判定 | `section_meetings (section_id, weekday)` + `USING GIN (weeks)` / `USING GiST (week_range)` | B-tree + GIN / GiST | 加速周次交集 `&&` 与星期连接过滤 |
| 按课程池反查适用学分规则 | `rule_constraints USING GIN (target_pools)` | GIN 索引 | 加速 `target_pools && ARRAY[...]` 规则匹配 |
| 快速定位高风险禁报规则 | `eligibility_rules (template_id, course_code) WHERE eligibility_status = 'denied'` | 部分索引（Partial Index） | 缩小索引体积，加速禁报拦截 |

---

## 5. 核心 ACID 事务边界与并发控制（对应报告 4.2）

默认连接使用 `autocommit=True`（读查询不挂起空闲事务），所有多步写操作必须包裹在显式 PostgreSQL 事务中：

### 事务 T1：原子替换成员锁定班次（`update_member_locks`）
1. `BEGIN`（默认 `READ COMMITTED` 隔离级别）；
2. `SELECT ... FROM shared_plans p WHERE p.plan_id = $1 FOR UPDATE OF p;` — 对共享计划加**行级排他锁**，串行化两窗口并发改课，避免 `LEFT JOIN` 上直接 `FOR UPDATE` 报错；
3. 校验 `(plan_id, member_id)` 归属；
4. `DELETE FROM member_locked_sections WHERE plan_id = $1 AND member_id = $2;`；
5. 逐条 `INSERT INTO member_locked_sections`（由 PG 原生外键与唯一约束兜底）并核对班次所属学期等于 `shared_plans.semester`；
6. `UPDATE shared_plans SET updated_at = NOW() WHERE plan_id = $1;`；
7. `COMMIT`；任一步抛出 `ForeignKeyViolation`、`UniqueViolation` 或跨学期异常时自动 `ROLLBACK`，原锁定记录完好保留。

### 事务 T2：原子导入好友 `StudentProfile` JSON（`import_student_profile`）
1. `BEGIN` → `FOR UPDATE OF p` 锁定目标 `shared_plans` 行；
2. `UPSERT` `plan_members`（绑定 `rule_template_id`、`rule_overrides`、`course_overrides`、`preferences`）；
3. 原子替换该成员的 `member_completed_courses`、`member_locked_sections`、`member_busy_slots`；
4. `UPDATE shared_plans SET updated_at = NOW()` → `COMMIT`（若 JSON 中含任意非法 `section_id` 或非法周次，整份导入自动 `ROLLBACK`）。

---

## 6. 核心 SQL 查询模板：基于 PG 数组重叠的时间冲突检测

```sql
-- 查找计划内某成员在指定学期中，与已锁班次发生「同星期 + 节次区间重叠 + 实际周次数组重叠」的候选班次
SELECT
    cand.section_id      AS candidate_section_id,
    lk.section_id        AS locked_section_id,
    cm.weekday,
    GREATEST(cm.start_period, lm.start_period) AS overlap_start_period,
    LEAST(cm.end_period, lm.end_period)        AS overlap_end_period
FROM sections cand
JOIN section_meetings cm ON cm.section_id = cand.section_id
JOIN member_locked_sections lk
  ON lk.plan_id = %s AND lk.member_id = %s AND lk.section_id <> cand.section_id
JOIN section_meetings lm ON lm.section_id = lk.section_id
WHERE cand.semester = %s
  AND cm.weekday = lm.weekday
  AND cm.start_period <= lm.end_period
  AND lm.start_period <= cm.end_period
  AND cm.weeks && lm.weeks;
```

---

## 7. 本地 PostgreSQL 实测验证

```bash
pytest tests/test_model4_postgresql.py -v
```
