# Model 3：免账号便携式学生个人档案建模说明（v1.0）

Model 3（`StudentProfile`）将一位学生与选课相关的全部个人状态封装为**一份轻量、可导入导出的 JSON 文件**，实现“**免注册账号、本地优先、通过 QQ/微信互传 JSON 即可与好友联合选课**”的协作体验。

- Schema：`schemas/student-profile.schema.json`
- 样例：`examples/student-profile-ai.sample.json`（引用 Model 1 中的 `ustc/grad/0854/085410-ai-saids-2025`）

---

## 1. 核心组成

1. **`profile`（脱敏身份）**：仅保留 `nickname`、`degree_level`、`college`、`major_name`、`cohort_year`，不采集真实学号、密码或教务 Cookie。
2. **`academic_rules`（衔接 Model 1 规则与个人自由覆盖）**：
   - `rule_template_id`：绑定 `rules/` 下的具体社区规则模板（校验器会拦截不存在或抽象基线模板）；
   - `rule_overrides` / `custom_rules`：允许学生自由微调任何学分阈值、门数上限或新增个人规则；
   - `course_overrides`：允许对任意课程覆盖认定标签（如将外专业课标为 `cross_major_elective`）、修改学分或记录导师审批状态。
3. **`completed_courses` & `completed_milestones`（已修进度）**：记录已修课程、分数与必修环节进度，驱动实时学分缺口计算与加权平均分审计（如专业基础课 ≥ 75 分）。
4. **`schedule`（本学期课表与占位）**：记录 `locked_section_ids`（本学期已锁班次）、`wishlist_course_codes`（想同修/关注的课程）与 `busy_slots`（自定义强/软冲突占位，如实验室组会）。
5. **`preferences`（选课偏好）**：早八、常驻校区、评课底线与自然语言备注，用于排序与 DeepSeek AI 顾问权衡推荐。

---

## 2. PostgreSQL 关系表映射（供 B 同学 ER 建模与约束设计）

| 对应 PostgreSQL 表 | 主键 / 唯一约束 | 关键字段与特性 |
|---|---|---|
| `plan_members` | `(plan_id, member_id)` PK | 绑定 `rule_template_id` 与脱敏 `profile_meta JSONB` |
| `member_rule_customizations` | `(plan_id, member_id)` PK | `rule_overrides JSONB`、`course_overrides JSONB`、`preferences JSONB` |
| `member_completed_courses` | `UNIQUE (plan_id, member_id, course_code)` | `CHECK (score BETWEEN 0 AND 100)`、`TEXT[]` (`tags`) |
| `member_locked_sections` | `UNIQUE (plan_id, member_id, section_id)` | 外键引用 `plan_members` 与 `sections`，导入与改课走单事务 + `FOR UPDATE` |
| `member_busy_slots` | `slot_id` BIGSERIAL PK | `CHECK (weekday BETWEEN 1 AND 7)`、`CHECK (end_period >= start_period)`、`SMALLINT[]` (`weeks`)、`hard BOOLEAN` |

---

## 3. 本地校验

```bash
python scripts/validate_student_profile.py
pytest tests/test_model3_student_profile.py -v
```
