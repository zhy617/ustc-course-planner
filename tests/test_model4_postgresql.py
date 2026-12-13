"""Model 4（PostgreSQL 关系表 DDL、静态约束、数组重叠查询与 ACID 事务回滚）实测集成测试。

使用独立临时 schema `model4_pg_test` 运行 001_initial.sql，不污染默认 public schema；
若本地 PostgreSQL 未启动则自动 skip。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DDL_PATH = PROJECT_ROOT / "db" / "migrations" / "001_initial.sql"
DEFAULT_DSN = "postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner"
TEST_SCHEMA = "model4_pg_test"


@pytest.fixture(scope="module")
def _pg_available():
    dsn = os.environ.get("DATABASE_URL", DEFAULT_DSN)
    try:
        conn = psycopg.connect(dsn, autocommit=True, connect_timeout=3)
        conn.close()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL 尚未启动 ({dsn}): {exc}")


@pytest.fixture()
def pg_schema_conn(_pg_available):
    """在独立 schema 内干净执行 001_initial.sql，测试完毕后自动清理。"""
    dsn = os.environ.get("DATABASE_URL", DEFAULT_DSN)
    conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=True)
    with conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE; CREATE SCHEMA {TEST_SCHEMA};")
        cur.execute(f"SET search_path TO {TEST_SCHEMA};")
        cur.execute(DDL_PATH.read_text(encoding="utf-8"))
    try:
        yield conn
    finally:
        with conn.cursor() as cur:
            cur.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE;")
        conn.close()


def _seed_minimal_models(conn: psycopg.Connection) -> None:
    """灌入一组最小闭环数据（串联 Model 1 + Model 2 + Model 3）。"""
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO source_records (source_id, title, applicable_scope)
                VALUES ('src-2026fa', '2026秋测试快照', 'USTC 2026-Fall');
                """
            )
            cur.execute(
                """
                INSERT INTO rule_templates (template_id, degree_level, college, major_code, major_name, title, cohort_years, source_id)
                VALUES ('ustc/grad/0854/085410-ai-saids-2025', 'master_prof', '人工智能与数据科学学院', '085410', '人工智能', '人工智能专硕 2025细则', ARRAY[2025, 2026], 'src-2026fa');
                """
            )
            cur.execute(
                """
                INSERT INTO rule_pools (template_id, pool_key, label, selector_type, selector_config)
                VALUES ('ustc/grad/0854/085410-ai-saids-2025', 'quality_q', '素质类课程', 'code_regex', '{"type":"code_regex","pattern":".*Q$"}'::jsonb);
                """
            )
            cur.execute(
                """
                INSERT INTO rule_constraints (template_id, rule_key, rule_type, label, target_pools, metric, min_val)
                VALUES ('ustc/grad/0854/085410-ai-saids-2025', 'pro-combined-min', 'threshold', '选修+必修>=23学分', ARRAY['math_foundation','domain_foundation','domain_elective'], 'credits', 23.0);
                """
            )
            cur.execute(
                """
                INSERT INTO courses (course_code, course_name, credits, department, education_level) VALUES
                    ('COMP6108P', '高级数据库系统', 3.5, '计算机科学与技术学院', 'grad'),
                    ('DSCI6002P', '深度学习', 4.0, '人工智能与数据科学学院', 'grad'),
                    ('SEM101', '专题讲座', 1.0, '教务处', 'grad');
                """
            )
            cur.execute(
                """
                INSERT INTO sections (section_id, semester, course_code, section_no, instructors, campus, source_id) VALUES
                    ('COMP6108P.01', '2026-Fall', 'COMP6108P', '01', ARRAY['金老师'], '高新区', 'src-2026fa'),
                    ('DSCI6002P.01', '2026-Fall', 'DSCI6002P', '01', ARRAY['张老师'], '高新区', 'src-2026fa'),
                    ('SEM101.W8', '2026-Fall', 'SEM101', '01', ARRAY['赵老师'], '东区', 'src-2026fa'),
                    ('SEM101.W9', '2026-Fall', 'SEM101', '02', ARRAY['赵老师'], '东区', 'src-2026fa');
                """
            )
            # COMP6108P.01: 周二 1-2 节, 第 1-8 周
            # SEM101.W8:    周二 1-2 节, 仅第 8 周（与 COMP6108P.01 冲突）
            # SEM101.W9:    周二 1-2 节, 仅第 9 周（与 COMP6108P.01 不冲突）
            cur.execute(
                """
                INSERT INTO section_meetings (section_id, weekday, start_period, end_period, week_range, weeks, room) VALUES
                    ('COMP6108P.01', 2, 1, 2, int4range(1, 8, '[]'), ARRAY[1,2,3,4,5,6,7,8]::SMALLINT[], 'GT-C204'),
                    ('DSCI6002P.01', 4, 3, 5, int4range(1, 16, '[]'), ARRAY[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16]::SMALLINT[], 'GT-B102'),
                    ('SEM101.W8', 2, 1, 2, int4range(8, 8, '[]'), ARRAY[8]::SMALLINT[], '水上报告厅'),
                    ('SEM101.W9', 2, 1, 2, int4range(9, 9, '[]'), ARRAY[9]::SMALLINT[], '水上报告厅');
                """
            )
            cur.execute(
                """
                INSERT INTO course_reviews (course_code, instructor_name, icourse_score, review_count, student_comments, source_id)
                VALUES ('COMP6108P', '金老师', 8.7, 64, %s::jsonb, 'src-2026fa');
                """,
                (json.dumps([{"semester": "2025秋", "rating": 9, "content": "PostgreSQL 项目收获大"}], ensure_ascii=False),),
            )
            cur.execute(
                """
                INSERT INTO shared_plans (plan_id, title, semester, target_course_code)
                VALUES ('plan-1', '甲乙同修计划', '2026-Fall', 'COMP6108P');
                """
            )
            cur.execute(
                """
                INSERT INTO plan_members (plan_id, member_id, nickname, degree_level, rule_template_id)
                VALUES ('plan-1', 'A', '甲', 'master_prof', 'ustc/grad/0854/085410-ai-saids-2025');
                """
            )
            # 历史已修课程（不在本学期 courses 表中，验证刻意弱外键设计允许导入历史成绩）
            cur.execute(
                """
                INSERT INTO member_completed_courses (plan_id, member_id, course_code, course_name, credits, score, semester)
                VALUES ('plan-1', 'A', 'HIST2022_OLD', '过往学期已修课', 3.0, 90.0, '2023-Fall');
                """
            )
            cur.execute(
                """
                INSERT INTO member_locked_sections (plan_id, member_id, section_id)
                VALUES ('plan-1', 'A', 'SEM101.W9');
                """
            )


def test_ddl_creates_all_13_domain_tables(pg_schema_conn):
    with pg_schema_conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = %s
            ORDER BY table_name;
            """,
            (TEST_SCHEMA,),
        )
        tables = {row["table_name"] for row in cur.fetchall()}

    expected = {
        "schema_migrations",
        "source_records",
        "rule_templates",
        "rule_pools",
        "rule_constraints",
        "courses",
        "sections",
        "section_meetings",
        "course_reviews",
        "eligibility_rules",
        "shared_plans",
        "plan_members",
        "member_completed_courses",
        "member_locked_sections",
        "member_busy_slots",
    }
    assert expected.issubset(tables)


def test_static_check_unique_and_fk_constraints_reject_invalid_rows(pg_schema_conn):
    _seed_minimal_models(pg_schema_conn)

    # 1. 非法星期 weekday=8 -> CheckViolation
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg_schema_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO section_meetings (section_id, weekday, start_period, end_period, week_range, weeks)
                VALUES ('DSCI6002P.01', 8, 1, 2, int4range(1, 8, '[]'), ARRAY[1,2]::SMALLINT[]);
                """
            )

    # 2. 结束节次小于起始节次 -> CheckViolation
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg_schema_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO member_busy_slots (plan_id, member_id, label, weekday, start_period, end_period, week_range, weeks)
                VALUES ('plan-1', 'A', '非法占位', 3, 7, 5, int4range(1, 8, '[]'), ARRAY[1]::SMALLINT[]);
                """
            )

    # 3. 评课分数超出 0..10 -> CheckViolation
    with pytest.raises(psycopg.errors.CheckViolation):
        with pg_schema_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO course_reviews (course_code, instructor_name, icourse_score, review_count)
                VALUES ('DSCI6002P', '张老师', 10.5, 10);
                """
            )

    # 4. 重复锁同一班次 -> UniqueViolation
    with pytest.raises(psycopg.errors.UniqueViolation):
        with pg_schema_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO member_locked_sections (plan_id, member_id, section_id)
                VALUES ('plan-1', 'A', 'SEM101.W9');
                """
            )


def test_pg_array_overlap_sql_distinguishes_week_8_vs_week_9(pg_schema_conn):
    """验证 Model 4 核心 SQL（cm.weeks && lm.weeks）能精确区分第 9 周不冲突与第 8 周冲突。"""
    _seed_minimal_models(pg_schema_conn)

    conflict_sql = """
        SELECT cand.section_id AS candidate_section_id, lk.section_id AS locked_section_id
        FROM sections cand
        JOIN section_meetings cm ON cm.section_id = cand.section_id
        JOIN member_locked_sections lk
          ON lk.plan_id = %s AND lk.member_id = %s AND lk.section_id <> cand.section_id
        JOIN section_meetings lm ON lm.section_id = lk.section_id
        WHERE cand.semester = %s
          AND cand.section_id = 'COMP6108P.01'
          AND cm.weekday = lm.weekday
          AND cm.start_period <= lm.end_period
          AND lm.start_period <= cm.end_period
          AND cm.weeks && lm.weeks;
    """

    # 当前甲仅锁 SEM101.W9（第 9 周）-> COMP6108P.01（第 1-8 周）无冲突
    with pg_schema_conn.cursor() as cur:
        cur.execute(conflict_sql, ("plan-1", "A", "2026-Fall"))
        assert cur.fetchall() == []

    # 切换锁定为 SEM101.W8（第 8 周）-> 命中周次数组重叠冲突
    with pg_schema_conn.transaction():
        with pg_schema_conn.cursor() as cur:
            cur.execute("DELETE FROM member_locked_sections WHERE plan_id = 'plan-1' AND member_id = 'A';")
            cur.execute("INSERT INTO member_locked_sections (plan_id, member_id, section_id) VALUES ('plan-1', 'A', 'SEM101.W8');")

    with pg_schema_conn.cursor() as cur:
        cur.execute(conflict_sql, ("plan-1", "A", "2026-Fall"))
        rows = cur.fetchall()
        assert len(rows) == 1
        assert rows[0]["locked_section_id"] == "SEM101.W8"


def test_acid_transaction_for_update_of_p_rolls_back_on_fk_failure(pg_schema_conn):
    """验证 Model 4 事务 T1：FOR UPDATE OF p 加锁 + 半途外键失败时自动回滚，原锁课完好保留。"""
    _seed_minimal_models(pg_schema_conn)

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with pg_schema_conn.transaction():
            with pg_schema_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT p.plan_id, p.semester
                    FROM shared_plans p
                    LEFT JOIN courses c ON c.course_code = p.target_course_code
                    WHERE p.plan_id = %s
                    FOR UPDATE OF p;
                    """,
                    ("plan-1",),
                )
                assert cur.fetchone() is not None
                # 第一步：清空旧锁
                cur.execute("DELETE FROM member_locked_sections WHERE plan_id = 'plan-1' AND member_id = 'A';")
                # 第二步：插入 1 条合法 + 1 条非法外键班次 -> 触发回滚
                cur.execute("INSERT INTO member_locked_sections (plan_id, member_id, section_id) VALUES ('plan-1', 'A', 'DSCI6002P.01');")
                cur.execute("INSERT INTO member_locked_sections (plan_id, member_id, section_id) VALUES ('plan-1', 'A', 'INVALID_SECTION_999');")

    with pg_schema_conn.cursor() as cur:
        cur.execute("SELECT section_id FROM member_locked_sections WHERE plan_id = 'plan-1' AND member_id = 'A';")
        remaining = [r["section_id"] for r in cur.fetchall()]
    assert remaining == ["SEM101.W9"]
