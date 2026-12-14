"""Model 2 教务开课、上课时段、评课社区口碑与报名资格的纯 SQL 访问层。"""

from __future__ import annotations

from typing import Any

import psycopg


def list_courses_for_semester(conn: psycopg.Connection, semester: str) -> list[dict[str, Any]]:
    """查询指定学期有开课班次的全部课程。"""
    sql = """
        SELECT
            c.course_code,
            c.course_name,
            c.course_name_en,
            c.credits::FLOAT AS credits,
            c.department,
            c.education_level,
            c.course_category
        FROM courses c
        WHERE EXISTS (
            SELECT 1 FROM sections s
            WHERE s.semester = %s AND s.course_code = c.course_code
        )
        ORDER BY c.course_code;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (semester,))
        return [dict(r) for r in cur.fetchall()]


def list_departments_for_semester(conn: psycopg.Connection, semester: str) -> list[str]:
    """查询指定学期开课班次涉及的全部开课单位（用于筛选下拉框，零硬编码）。"""
    sql = """
        SELECT DISTINCT c.department
        FROM courses c
        JOIN sections s ON s.course_code = c.course_code
        WHERE s.semester = %s
          AND c.department IS NOT NULL
          AND btrim(c.department) <> ''
        ORDER BY c.department;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (semester,))
        return [str(r["department"]) for r in cur.fetchall()]


def list_sections_with_meetings(
    conn: psycopg.Connection,
    semester: str,
    course_code: str | None = None,
    *,
    search_query: str | None = None,
    department: str | None = None,
    education_level: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """查询指定学期（及可选课程号/关键词/开课单位/培养层次）的班次及其精确上课时段列表。"""
    params: list[Any] = [semester]
    extra_clauses: list[str] = []
    if course_code:
        extra_clauses.append("AND s.course_code = %s")
        params.append(course_code)
    if search_query and search_query.strip():
        like = f"%{search_query.strip()}%"
        extra_clauses.append(
            "AND (s.section_id ILIKE %s OR s.course_code ILIKE %s OR c.course_name ILIKE %s OR array_to_string(s.instructors, ' ') ILIKE %s OR COALESCE(c.department, '') ILIKE %s)"
        )
        params.extend([like, like, like, like, like])
    if department and department.strip():
        extra_clauses.append("AND c.department = %s")
        params.append(department.strip())
    if education_level and education_level.strip():
        extra_clauses.append("AND c.education_level = %s")
        params.append(education_level.strip())

    limit_clause = ""
    if limit is not None and limit > 0:
        limit_clause = "LIMIT %s"
        params.append(limit)
    if offset and offset > 0:
        limit_clause += " OFFSET %s"
        params.append(int(offset))

    sec_sql = f"""
        SELECT
            s.section_id,
            s.ustc_lesson_id,
            s.semester,
            s.course_code,
            c.course_name,
            c.credits::FLOAT AS credits,
            c.department,
            c.education_level,
            c.course_category,
            s.section_no,
            s.instructors,
            s.campus,
            s.course_type,
            s.exam_mode,
            s.teach_lang,
            s.capacity,
            s.enrolled_count,
            s.target_admin_classes,
            s.source_id,
            sr.title AS source_title,
            sr.source_url,
            sr.verified_at
        FROM sections s
        JOIN courses c ON c.course_code = s.course_code
        LEFT JOIN source_records sr ON sr.source_id = s.source_id
        WHERE s.semester = %s
          {' '.join(extra_clauses)}
        ORDER BY s.course_code, s.section_no, s.section_id
        {limit_clause};
    """

    with conn.cursor() as cur:
        cur.execute(sec_sql, params)
        sections = [dict(row) for row in cur.fetchall()]

    if not sections:
        return []

    section_ids = [sec["section_id"] for sec in sections]
    meetings_map = fetch_meetings_by_section_ids(conn, section_ids)
    for sec in sections:
        instructors = list(sec.get("instructors") or [])
        sec["instructors"] = instructors
        sec["instructor_name"] = "、".join(instructors) if instructors else "待定"
        sec["target_admin_classes"] = list(sec.get("target_admin_classes") or [])
        sec["meetings"] = meetings_map.get(sec["section_id"], [])

    return sections


def fetch_meetings_by_section_ids(
    conn: psycopg.Connection,
    section_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    """批量查询一组班次的精确上课时段。"""
    if not section_ids:
        return {}

    sql = """
        SELECT
            meeting_id,
            section_id,
            weekday,
            start_period,
            end_period,
            weeks,
            lower(week_range) AS week_start,
            upper(week_range) - 1 AS week_end,
            room,
            instructor
        FROM section_meetings
        WHERE section_id = ANY(%s)
        ORDER BY section_id, weekday, start_period, meeting_id;
    """
    grouped: dict[str, list[dict[str, Any]]] = {sid: [] for sid in section_ids}
    with conn.cursor() as cur:
        cur.execute(sql, (section_ids,))
        for row in cur.fetchall():
            item = dict(row)
            item["weeks"] = [int(w) for w in (item.get("weeks") or [])]
            item["location"] = item.get("room")
            grouped.setdefault(item["section_id"], []).append(item)
    return grouped


def list_eligibility_rules(
    conn: psycopg.Connection,
    template_ids: list[str],
    course_codes: list[str] | None = None,
) -> list[dict[str, Any]]:
    """批量读取培养规则模板在课程/班次上的报名资格依据。"""
    if not template_ids:
        return []

    params: list[Any] = [template_ids]
    course_clause = ""
    if course_codes:
        course_clause = "AND er.course_code = ANY(%s)"
        params.append(course_codes)

    sql = f"""
        SELECT
            er.rule_id,
            er.template_id,
            er.course_code,
            er.section_id,
            er.eligibility_status,
            er.rule_detail,
            er.extra_conditions,
            er.source_id,
            sr.title AS source_title,
            sr.source_url,
            sr.applicable_scope,
            sr.verified_at
        FROM eligibility_rules er
        LEFT JOIN source_records sr ON sr.source_id = er.source_id
        WHERE er.template_id = ANY(%s)
          {course_clause}
        ORDER BY er.template_id, er.course_code, er.section_id NULLS FIRST, er.rule_id;
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def list_course_reviews(
    conn: psycopg.Connection,
    course_codes: list[str] | None = None,
) -> dict[tuple[str, str], dict[str, Any]]:
    """批量读取评课社区（icourse.club）按「课程号 + 任课教师」维度的评分与学生槽点。"""
    params: list[Any] = []
    where_clause = ""
    if course_codes:
        where_clause = "WHERE cr.course_code = ANY(%s)"
        params.append(course_codes)

    sql = f"""
        SELECT
            cr.course_code,
            cr.instructor_name,
            cr.icourse_page_id,
            cr.icourse_url,
            cr.icourse_score::FLOAT AS icourse_score,
            cr.review_count,
            cr.workload_tag,
            cr.grading_tag,
            cr.summary_text,
            cr.student_comments,
            cr.source_id,
            sr.title AS source_title,
            sr.verified_at
        FROM course_reviews cr
        LEFT JOIN source_records sr ON sr.source_id = cr.source_id
        {where_clause}
        ORDER BY cr.course_code, cr.instructor_name;
    """
    reviews: dict[tuple[str, str], dict[str, Any]] = {}
    with conn.cursor() as cur:
        cur.execute(sql, params)
        for row in cur.fetchall():
            item = dict(row)
            comments = item.get("student_comments")
            item["student_comments"] = comments if isinstance(comments, list) else []
            item["verified_at"] = str(item["verified_at"]) if item.get("verified_at") else None
            reviews[(item["course_code"], item["instructor_name"])] = item
    return reviews
