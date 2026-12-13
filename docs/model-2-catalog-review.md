# Model 2：学期开课快照与评课社区快照建模说明（v1.0）

Model 2 定义外部数据（中科大教务系统 `catalog.ustc.edu.cn` 与评课社区 `icourse.club`）进入本系统时的**标准化 JSON 契约**，将“数据抓取/清洗（D 负责）”与“PostgreSQL 入库及业务查询（A/B/C 负责）”彻底解耦。

---

## 1. Model 2A：`CatalogSnapshot`（教务开课快照）

- Schema：`schemas/catalog-snapshot.schema.json`
- 样例：`examples/catalog-2026-fall.sample.json`
- 对应源接口：`https://catalog.ustc.edu.cn/api/teach/lesson/list-for-teach/<semester_id>`（如 `461` 对应 2026 年秋季学期）

### 关键设计决策
1. **精确周次数组 `meetings[].weeks`**：中科大真实课表存在单双周与调休补课周（如样例中 `022063.01` 为 `1~5,7~15周` + `6周 周六补课`）。用升序去重整数数组可无损映射到 PostgreSQL `SMALLINT[]` 与 `INT4RANGE`。
2. **稳定业务键与对账字段**：
   - `section_id`（如 `022063.01`）为学期内唯一班次标识；
   - `ustc_lesson_id` 保留教务原始 ID 便于后续增量对账；
   - `raw_schedule_text` 保留原始排课文本便于抽检爬虫解析正确性；
   - `target_admin_classes` / `education_level` / `department` 为跨专业选课提供报名资格线索。

---

## 2. Model 2B：`ReviewSnapshot`（评课社区快照）

- Schema：`schemas/review-snapshot.schema.json`
- 样例：`examples/reviews-2026-fall.sample.json`
- 对应源站点：`https://icourse.club/course/<id>/`

### 关键设计决策
1. **按 `(course_code, instructor_name)` 严格区分**：同一门课不同教师给分与作业量差异大，禁止拿其他教师评分顶替。
2. **结构化口碑 + 学生吐槽**：同时保留 `icourse_score`（0–10）、`review_count`、`workload_tag`、`grading_tag`、`summary_text` 与 `student_comments[]`（`pros` / `criticism` / `content`），直接支撑前端卡片与 DeepSeek AI 避坑分析。

---

## 3. PostgreSQL 关系表映射（供 B 同学 ER 建模与约束设计）

| 来源 | PostgreSQL 表 | 键与约束 | 关键类型/特性 |
|---|---|---|---|
| Model 2A | `source_records` | `source_id` PK | 来源溯源与抓取时间 |
| Model 2A | `courses` | `course_code` PK | `CHECK (credits > 0)` |
| Model 2A | `sections` | `section_id` PK；`UNIQUE (semester, course_code, section_no)` | `TEXT[]` (`instructors`, `target_admin_classes`)、`JSONB` (`extra`) |
| Model 2A | `section_meetings` | `meeting_id` BIGSERIAL PK | `CHECK (weekday BETWEEN 1 AND 7)`、`CHECK (end_period >= start_period)`、`SMALLINT[]`、`INT4RANGE` |
| Model 2B | `course_reviews` | `UNIQUE (course_code, instructor_name)` | `CHECK (icourse_score BETWEEN 0 AND 10)`、`JSONB` (`student_comments`) |

---

## 4. 本地校验

```bash
python scripts/validate_catalog_reviews.py
pytest tests/test_model2_catalog_review.py -v
```
