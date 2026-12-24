"""Model 3 共享计划、成员档案、已修课、锁定班次与自定占位的纯 SQL 访问层。"""

from __future__ import annotations

from typing import Any

import psycopg

from app.repositories.catalog_repo import fetch_meetings_by_section_ids


def get_default_plan_id(conn: psycopg.Connection) -> str | None:
    """返回首个可用共享计划 ID（优先 demo-plan）。"""
    sql = """
        SELECT plan_id
        FROM shared_plans
        ORDER BY CASE WHEN plan_id = 'demo-plan' THEN 0 ELSE 1 END, created_at ASC
        LIMIT 1;
    """
    with conn.cursor() as cur:
        cur.execute(sql)
        row = cur.fetchone()
        return row["plan_id"] if row else None


def get_plan(
    conn: psycopg.Connection,
    plan_id: str,
    for_update: bool = False,
) -> dict[str, Any] | None:
    """查询共享计划主记录；for_update=True 时使用 FOR UPDATE OF p 锁定主表行。"""
    lock_clause = "FOR UPDATE OF p" if for_update else ""
    sql = f"""
        SELECT
            p.plan_id,
            p.title,
            p.semester,
            p.target_course_code,
            c.course_name AS target_course_name,
            p.created_at,
            p.updated_at
        FROM shared_plans p
        LEFT JOIN courses c ON c.course_code = p.target_course_code
        WHERE p.plan_id = %s
        {lock_clause};
    """
    with conn.cursor() as cur:
        cur.execute(sql, (plan_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def list_plan_members(conn: psycopg.Connection, plan_id: str) -> list[dict[str, Any]]:
    """查询共享计划的所有成员及其绑定的规则模板与个人覆盖设置。"""
    sql = """
        SELECT
            pm.plan_id,
            pm.member_id,
            pm.schedule_version,
            pm.nickname,
            pm.degree_level,
            pm.college,
            pm.major_name,
            pm.cohort_year,
            pm.rule_template_id,
            pm.sort_order,
            pm.rule_overrides,
            pm.custom_rules,
            pm.course_overrides,
            pm.completed_milestones,
            pm.wishlist_course_codes,
            pm.preferences,
            rt.title AS rule_template_title,
            rt.source_id AS rule_source_id,
            sr.verified_at AS rule_verified_at
        FROM plan_members pm
        LEFT JOIN rule_templates rt ON rt.template_id = pm.rule_template_id
        LEFT JOIN source_records sr ON sr.source_id = rt.source_id
        WHERE pm.plan_id = %s
        ORDER BY pm.sort_order ASC, pm.member_id ASC;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (plan_id,))
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        r["display_name"] = r["nickname"]
        r["short_name"] = r["nickname"].split("（")[0]
        r["wishlist_course_codes"] = list(r.get("wishlist_course_codes") or [])
        r["rule_overrides"] = list(r.get("rule_overrides") or [])
        r["custom_rules"] = list(r.get("custom_rules") or [])
        r["course_overrides"] = dict(r.get("course_overrides") or {})
        r["completed_milestones"] = list(r.get("completed_milestones") or [])
        r["preferences"] = dict(r.get("preferences") or {})
    return rows


def list_member_completed_courses(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str | None = None,
) -> list[dict[str, Any]]:
    """查询共享计划成员的已修课程记录。"""
    params: list[Any] = [plan_id]
    mem_clause = ""
    if member_id is not None:
        mem_clause = "AND member_id = %s"
        params.append(member_id)

    sql = f"""
        SELECT
            record_id,
            plan_id,
            member_id,
            course_code,
            course_name,
            credits::FLOAT AS credits,
            score::FLOAT AS score,
            passed,
            semester,
            tags,
            status
        FROM member_completed_courses
        WHERE plan_id = %s
          {mem_clause}
        ORDER BY member_id, semester NULLS LAST, course_code;
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        r["tags"] = list(r.get("tags") or [])
    return rows


def get_member_schedule(conn: psycopg.Connection, plan_id: str, member_id: str) -> dict[str, Any] | None:
    """单条查询同时读取版本和班次，避免 READ COMMITTED 下两次查询看到不同提交。"""
    return conn.execute(
        """
        SELECT pm.schedule_version,
               ARRAY(SELECT l.section_id FROM member_locked_sections l
                     WHERE l.plan_id = pm.plan_id AND l.member_id = pm.member_id
                     ORDER BY l.section_id) AS locked_section_ids
        FROM plan_members pm WHERE pm.plan_id = %s AND pm.member_id = %s
        """,
        (plan_id, member_id),
    ).fetchone()


def advance_schedule_version(conn: psycopg.Connection, plan_id: str, member_id: str) -> int:
    return conn.execute(
        """UPDATE plan_members SET schedule_version = DEFAULT
           WHERE plan_id = %s AND member_id = %s RETURNING schedule_version""",
        (plan_id, member_id),
    ).fetchone()["schedule_version"]


def list_member_locked_sections(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str | None = None,
) -> list[dict[str, Any]]:
    """查询共享计划中成员已锁定的全部班次及精确上课时段。"""
    params: list[Any] = [plan_id]
    mem_clause = ""
    if member_id is not None:
        mem_clause = "AND mls.member_id = %s"
        params.append(member_id)

    sql = f"""
        SELECT
            mls.lock_id,
            mls.plan_id,
            mls.member_id,
            mls.section_id,
            mls.locked_at,
            s.semester,
            s.course_code,
            c.course_name,
            c.credits::FLOAT AS credits,
            s.section_no,
            s.instructors,
            s.campus
        FROM member_locked_sections mls
        JOIN sections s ON s.section_id = mls.section_id
        JOIN courses c ON c.course_code = s.course_code
        WHERE mls.plan_id = %s
          {mem_clause}
        ORDER BY mls.member_id, s.course_code, s.section_no, mls.lock_id;
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        locks = [dict(r) for r in cur.fetchall()]

    if not locks:
        return []

    section_ids = list({lk["section_id"] for lk in locks})
    meetings_map = fetch_meetings_by_section_ids(conn, section_ids)
    for lk in locks:
        lk["instructors"] = list(lk.get("instructors") or [])
        lk["meetings"] = meetings_map.get(lk["section_id"], [])
    return locks


def list_member_busy_slots(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str | None = None,
) -> list[dict[str, Any]]:
    """查询共享计划成员的个人自定义占位时段（强/软冲突）。"""
    params: list[Any] = [plan_id]
    mem_clause = ""
    if member_id is not None:
        mem_clause = "AND member_id = %s"
        params.append(member_id)

    sql = f"""
        SELECT
            slot_id,
            plan_id,
            member_id,
            label,
            weekday,
            start_period,
            end_period,
            weeks,
            lower(week_range) AS week_start,
            upper(week_range) - 1 AS week_end,
            hard
        FROM member_busy_slots
        WHERE plan_id = %s
          {mem_clause}
        ORDER BY member_id, weekday, start_period, slot_id;
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        r["weeks"] = [int(w) for w in (r.get("weeks") or [])]
    return rows


def delete_member_locks(conn: psycopg.Connection, plan_id: str, member_id: str) -> int:
    sql = "DELETE FROM member_locked_sections WHERE plan_id = %s AND member_id = %s;"
    with conn.cursor() as cur:
        cur.execute(sql, (plan_id, member_id))
        return cur.rowcount


def insert_member_lock(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    section_id: str,
) -> None:
    sql = """
        INSERT INTO member_locked_sections (plan_id, member_id, section_id)
        VALUES (%s, %s, %s);
    """
    with conn.cursor() as cur:
        cur.execute(sql, (plan_id, member_id, section_id))


def get_section_semester(conn: psycopg.Connection, section_id: str) -> str | None:
    sql = "SELECT semester FROM sections WHERE section_id = %s;"
    with conn.cursor() as cur:
        cur.execute(sql, (section_id,))
        row = cur.fetchone()
        return row["semester"] if row else None


def touch_plan_updated_at(conn: psycopg.Connection, plan_id: str) -> None:
    sql = "UPDATE shared_plans SET updated_at = NOW() WHERE plan_id = %s;"
    with conn.cursor() as cur:
        cur.execute(sql, (plan_id,))
