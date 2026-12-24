"""Model 1/2/3 JSON 契约与 Model 4 PostgreSQL 数据库之间的幂等导入与导出服务。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import psycopg

from app.db import transaction
from app.repositories import plan_repo
from app.services.catalog_review_validator import (
    validate_catalog_snapshot,
    validate_review_snapshot,
)
from app.services.rule_loader import DEFAULT_RULES_DIR, validate_all_rules
from app.services.student_profile_validator import validate_student_profile
from app.services.schedule_version import check_version


class ImportPlanNotFoundError(LookupError):
    """导入目标共享计划不存在。"""


def sync_rule_templates_to_db(
    conn: psycopg.Connection,
    rules_dir: Path = DEFAULT_RULES_DIR,
) -> list[str]:
    """校验并展开 rules/ustc/**/*.json（Model 1），在单个事务中幂等同步到 PostgreSQL。"""
    resolved_profiles = validate_all_rules(rules_dir)
    synced_ids: list[str] = []

    with transaction(conn):
        with conn.cursor() as cur:
            for item in resolved_profiles:
                meta = item["meta"]
                tpl_id = meta["id"]
                src = meta.get("source") or {}
                src_id: str | None = None
                if src.get("doc_title"):
                    src_id = f"rule-src:{tpl_id}"[:64]
                    cur.execute(
                        """
                        INSERT INTO source_records (source_id, title, source_url, applicable_scope, verified_at, notes)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (source_id) DO UPDATE SET
                            title = EXCLUDED.title,
                            source_url = EXCLUDED.source_url,
                            applicable_scope = EXCLUDED.applicable_scope,
                            verified_at = EXCLUDED.verified_at,
                            notes = EXCLUDED.notes;
                        """,
                        (
                            src_id,
                            src["doc_title"],
                            src.get("doc_url"),
                            meta.get("title") or tpl_id,
                            src.get("verified_at"),
                            ", ".join(src.get("contributors") or []),
                        ),
                    )

                cur.execute(
                    """
                    INSERT INTO rule_templates (
                        template_id, school, degree_level, college, category_code,
                        major_code, major_name, track, title, cohort_years,
                        extends, is_abstract, equivalents, substitutions, meta, source_id, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, NOW())
                    ON CONFLICT (template_id) DO UPDATE SET
                        school = EXCLUDED.school,
                        degree_level = EXCLUDED.degree_level,
                        college = EXCLUDED.college,
                        category_code = EXCLUDED.category_code,
                        major_code = EXCLUDED.major_code,
                        major_name = EXCLUDED.major_name,
                        track = EXCLUDED.track,
                        title = EXCLUDED.title,
                        cohort_years = EXCLUDED.cohort_years,
                        extends = EXCLUDED.extends,
                        is_abstract = EXCLUDED.is_abstract,
                        equivalents = EXCLUDED.equivalents,
                        substitutions = EXCLUDED.substitutions,
                        meta = EXCLUDED.meta,
                        source_id = EXCLUDED.source_id,
                        updated_at = NOW();
                    """,
                    (
                        tpl_id,
                        meta.get("school", "USTC"),
                        meta["degree_level"],
                        meta.get("college"),
                        meta.get("category_code"),
                        meta.get("major_code"),
                        meta.get("major_name"),
                        meta.get("track"),
                        meta["title"],
                        meta["cohort_years"],
                        item.get("resolved_extends") or [],
                        bool(meta["is_abstract"]),
                        json.dumps(item.get("equivalents") or [], ensure_ascii=False),
                        json.dumps(item.get("substitutions") or [], ensure_ascii=False),
                        json.dumps(meta, ensure_ascii=False),
                        src_id,
                    ),
                )

                # 重建展开后的 pools 与 constraints，保证与最新 JSON 模板一致
                cur.execute("DELETE FROM rule_pools WHERE template_id = %s;", (tpl_id,))
                for pool_key, pool_def in (item.get("pools") or {}).items():
                    sel = pool_def["selector"]
                    cur.execute(
                        """
                        INSERT INTO rule_pools (template_id, pool_key, label, selector_type, selector_config, note)
                        VALUES (%s, %s, %s, %s, %s::jsonb, %s);
                        """,
                        (
                            tpl_id,
                            pool_key,
                            pool_def["label"],
                            sel["type"],
                            json.dumps(sel, ensure_ascii=False),
                            pool_def.get("note"),
                        ),
                    )

                cur.execute("DELETE FROM rule_constraints WHERE template_id = %s;", (tpl_id,))
                for rule in item.get("rules") or []:
                    rtype = rule["type"]
                    target_pools: list[str] = []
                    if rtype == "threshold":
                        target_pools = list(rule.get("pools") or [])
                    elif rtype == "require_all" and rule.get("pool"):
                        target_pools = [rule["pool"]]
                    elif rtype == "grade_policy":
                        target_pools = list(rule.get("weighted_avg_pools") or [])

                    cur.execute(
                        """
                        INSERT INTO rule_constraints (
                            template_id, rule_key, rule_type, label, target_pools,
                            source_pool, target_transfer_pool, metric, min_val, max_val,
                            requires_approval, rule_config
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
                        """,
                        (
                            tpl_id,
                            rule["id"],
                            rtype,
                            rule["label"],
                            target_pools,
                            rule.get("source_pool"),
                            rule.get("target_pool"),
                            rule.get("metric"),
                            rule.get("min"),
                            rule.get("max"),
                            bool(rule.get("requires_approval", False)),
                            json.dumps(rule, ensure_ascii=False),
                        ),
                    )

                synced_ids.append(tpl_id)

    return synced_ids


def import_catalog_snapshot(
    conn: psycopg.Connection,
    data: dict[str, Any],
) -> dict[str, int]:
    """校验 Model 2A CatalogSnapshot 并在单个事务内幂等导入 PostgreSQL。"""
    validate_catalog_snapshot(data)
    semester = data["semester"]["code"]
    src = data["source"]

    courses_count = 0
    sections_count = 0
    meetings_count = 0

    with transaction(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO source_records (source_id, title, source_url, applicable_scope, fetched_at, notes)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (source_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    source_url = EXCLUDED.source_url,
                    applicable_scope = EXCLUDED.applicable_scope,
                    fetched_at = EXCLUDED.fetched_at,
                    notes = EXCLUDED.notes;
                """,
                (
                    src["source_id"],
                    src["title"],
                    src.get("url"),
                    f"{semester} ({data['semester']['name']})",
                    src.get("fetched_at"),
                    src.get("notes"),
                ),
            )

            seen_courses: set[str] = set()
            for sec in data["sections"]:
                c_code = sec["course_code"]
                if c_code not in seen_courses:
                    cur.execute(
                        """
                        INSERT INTO courses (
                            course_code, course_name, course_name_en, credits,
                            total_hours, department, education_level, course_category
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (course_code) DO UPDATE SET
                            course_name = EXCLUDED.course_name,
                            course_name_en = COALESCE(EXCLUDED.course_name_en, courses.course_name_en),
                            credits = EXCLUDED.credits,
                            total_hours = COALESCE(EXCLUDED.total_hours, courses.total_hours),
                            department = COALESCE(EXCLUDED.department, courses.department),
                            education_level = COALESCE(EXCLUDED.education_level, courses.education_level),
                            course_category = COALESCE(EXCLUDED.course_category, courses.course_category);
                        """,
                        (
                            c_code,
                            sec["course_name"],
                            sec.get("course_name_en"),
                            sec["credits"],
                            sec.get("total_hours"),
                            sec.get("department"),
                            sec.get("education_level"),
                            sec.get("course_category"),
                        ),
                    )
                    seen_courses.add(c_code)
                    courses_count += 1

                cur.execute(
                    """
                    INSERT INTO sections (
                        section_id, ustc_lesson_id, semester, course_code, section_no,
                        instructors, campus, course_type, exam_mode, teach_lang,
                        capacity, enrolled_count, target_admin_classes, raw_schedule_text,
                        extra, source_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                    ON CONFLICT (section_id) DO UPDATE SET
                        ustc_lesson_id = EXCLUDED.ustc_lesson_id,
                        semester = EXCLUDED.semester,
                        course_code = EXCLUDED.course_code,
                        section_no = EXCLUDED.section_no,
                        instructors = EXCLUDED.instructors,
                        campus = EXCLUDED.campus,
                        course_type = EXCLUDED.course_type,
                        exam_mode = EXCLUDED.exam_mode,
                        teach_lang = EXCLUDED.teach_lang,
                        capacity = EXCLUDED.capacity,
                        enrolled_count = EXCLUDED.enrolled_count,
                        target_admin_classes = EXCLUDED.target_admin_classes,
                        raw_schedule_text = EXCLUDED.raw_schedule_text,
                        extra = EXCLUDED.extra,
                        source_id = EXCLUDED.source_id;
                    """,
                    (
                        sec["section_id"],
                        sec.get("ustc_lesson_id"),
                        semester,
                        c_code,
                        sec["section_no"],
                        sec.get("instructors") or [],
                        sec.get("campus"),
                        sec.get("course_type"),
                        sec.get("exam_mode"),
                        sec.get("teach_lang"),
                        sec.get("capacity"),
                        sec.get("enrolled_count"),
                        sec.get("target_admin_classes") or [],
                        sec.get("raw_schedule_text"),
                        json.dumps(sec.get("extra") or {}, ensure_ascii=False),
                        src["source_id"],
                    ),
                )
                sections_count += 1

                cur.execute("DELETE FROM section_meetings WHERE section_id = %s;", (sec["section_id"],))
                for m in sec["meetings"]:
                    sorted_weeks = sorted(int(w) for w in m["weeks"])
                    cur.execute(
                        """
                        INSERT INTO section_meetings (
                            section_id, weekday, start_period, end_period,
                            week_range, weeks, room, instructor
                        )
                        VALUES (%s, %s, %s, %s, int4range(%s, %s, '[]'), %s::SMALLINT[], %s, %s);
                        """,
                        (
                            sec["section_id"],
                            m["weekday"],
                            m["start_period"],
                            m["end_period"],
                            sorted_weeks[0],
                            sorted_weeks[-1],
                            sorted_weeks,
                            m.get("room"),
                            m.get("instructor"),
                        ),
                    )
                    meetings_count += 1

    return {"courses": courses_count, "sections": sections_count, "meetings": meetings_count}


def import_review_snapshot(
    conn: psycopg.Connection,
    data: dict[str, Any],
) -> int:
    """校验 Model 2B ReviewSnapshot 并在单个事务内幂等导入 course_reviews。"""
    validate_review_snapshot(data)
    src = data["source"]
    imported = 0

    with transaction(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO source_records (source_id, title, source_url, applicable_scope, fetched_at, notes)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (source_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    source_url = EXCLUDED.source_url,
                    fetched_at = EXCLUDED.fetched_at,
                    notes = EXCLUDED.notes;
                """,
                (
                    src["source_id"],
                    src["title"],
                    src.get("url"),
                    "USTC 评课社区快照",
                    src.get("fetched_at"),
                    src.get("notes"),
                ),
            )

            for rev in data["reviews"]:
                cur.execute(
                    """
                    INSERT INTO course_reviews (
                        course_code, instructor_name, icourse_page_id, icourse_url,
                        icourse_score, review_count, workload_tag, grading_tag,
                        summary_text, student_comments, source_id, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, NOW())
                    ON CONFLICT (course_code, instructor_name) DO UPDATE SET
                        icourse_page_id = COALESCE(EXCLUDED.icourse_page_id, course_reviews.icourse_page_id),
                        icourse_url = COALESCE(EXCLUDED.icourse_url, course_reviews.icourse_url),
                        icourse_score = EXCLUDED.icourse_score,
                        review_count = EXCLUDED.review_count,
                        workload_tag = EXCLUDED.workload_tag,
                        grading_tag = EXCLUDED.grading_tag,
                        summary_text = EXCLUDED.summary_text,
                        student_comments = EXCLUDED.student_comments,
                        source_id = EXCLUDED.source_id,
                        updated_at = NOW();
                    """,
                    (
                        rev["course_code"],
                        rev["instructor_name"],
                        rev.get("icourse_page_id"),
                        rev.get("icourse_url"),
                        rev.get("icourse_score"),
                        rev["review_count"],
                        rev.get("workload_tag"),
                        rev.get("grading_tag"),
                        rev.get("summary_text"),
                        json.dumps(rev.get("student_comments") or [], ensure_ascii=False),
                        src["source_id"],
                    ),
                )
                imported += 1

    return imported


def import_student_profile(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    profile_data: dict[str, Any],
    *,
    rules_dir: Path | None = DEFAULT_RULES_DIR,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Model 4 事务 T2：原子导入好友 StudentProfile JSON 至共享计划成员，失败整体回滚。"""
    validate_student_profile(profile_data, rules_dir=rules_dir)

    prof = profile_data["profile"]
    acad = profile_data["academic_rules"]
    sched = profile_data["schedule"]

    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise ImportPlanNotFoundError(f"共享计划不存在: {plan_id}")

        current = plan_repo.get_member_schedule(conn, plan_id, member_id)
        check_version(current["schedule_version"] if current else None, expected_version)

        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO plan_members (
                    plan_id, member_id, nickname, degree_level, college, major_name,
                    cohort_year, rule_template_id, rule_overrides, custom_rules,
                    course_overrides, completed_milestones, wishlist_course_codes, preferences
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s::jsonb)
                ON CONFLICT (plan_id, member_id) DO UPDATE SET
                    nickname = EXCLUDED.nickname,
                    degree_level = EXCLUDED.degree_level,
                    college = EXCLUDED.college,
                    major_name = EXCLUDED.major_name,
                    cohort_year = EXCLUDED.cohort_year,
                    rule_template_id = EXCLUDED.rule_template_id,
                    rule_overrides = EXCLUDED.rule_overrides,
                    custom_rules = EXCLUDED.custom_rules,
                    course_overrides = EXCLUDED.course_overrides,
                    completed_milestones = EXCLUDED.completed_milestones,
                    wishlist_course_codes = EXCLUDED.wishlist_course_codes,
                    preferences = EXCLUDED.preferences,
                    schedule_version = EXCLUDED.schedule_version
                RETURNING schedule_version;
                """,
                (
                    plan_id,
                    member_id,
                    prof["nickname"],
                    prof["degree_level"],
                    prof.get("college"),
                    prof.get("major_name"),
                    prof.get("cohort_year"),
                    acad.get("rule_template_id"),
                    json.dumps(acad.get("rule_overrides") or [], ensure_ascii=False),
                    json.dumps(acad.get("custom_rules") or [], ensure_ascii=False),
                    json.dumps(acad.get("course_overrides") or {}, ensure_ascii=False),
                    json.dumps(profile_data.get("completed_milestones") or [], ensure_ascii=False),
                    sched.get("wishlist_course_codes") or [],
                    json.dumps(profile_data.get("preferences") or {}, ensure_ascii=False),
                ),
            )

            version = cur.fetchone()["schedule_version"]

            # 替换已修课程
            cur.execute(
                "DELETE FROM member_completed_courses WHERE plan_id = %s AND member_id = %s;",
                (plan_id, member_id),
            )
            for c in profile_data.get("completed_courses") or []:
                cur.execute(
                    """
                    INSERT INTO member_completed_courses (
                        plan_id, member_id, course_code, course_name, credits,
                        score, passed, semester, tags, status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    (
                        plan_id,
                        member_id,
                        c["code"],
                        c.get("name"),
                        c["credits"],
                        c.get("score"),
                        bool(c.get("passed", True)),
                        c.get("semester"),
                        c.get("tags") or [],
                        c.get("status", "completed"),
                    ),
                )

            # 替换锁定班次（非法 section_id 在此触发外键异常并回滚整个导入事务）
            plan_repo.delete_member_locks(conn, plan_id, member_id)
            for sid in sched["locked_section_ids"]:
                plan_repo.insert_member_lock(conn, plan_id, member_id, sid)
                sec_sem = plan_repo.get_section_semester(conn, sid)
                if sec_sem != plan["semester"]:
                    raise ValueError(f"班次 {sid} 属于学期 {sec_sem}，与计划学期 {plan['semester']} 不一致")

            # 替换自定义占位时段
            cur.execute(
                "DELETE FROM member_busy_slots WHERE plan_id = %s AND member_id = %s;",
                (plan_id, member_id),
            )
            for slot in sched.get("busy_slots") or []:
                sorted_weeks = sorted(int(w) for w in slot["weeks"])
                cur.execute(
                    """
                    INSERT INTO member_busy_slots (
                        plan_id, member_id, label, weekday, start_period, end_period,
                        week_range, weeks, hard
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, int4range(%s, %s, '[]'), %s::SMALLINT[], %s);
                    """,
                    (
                        plan_id,
                        member_id,
                        slot["label"],
                        slot["weekday"],
                        slot["start_period"],
                        slot["end_period"],
                        sorted_weeks[0],
                        sorted_weeks[-1],
                        sorted_weeks,
                        bool(slot.get("hard", True)),
                    ),
                )

            plan_repo.touch_plan_updated_at(conn, plan_id)

    return {
        "plan_id": plan_id,
        "member_id": member_id,
        "schedule_version": version,
        "completed_courses": len(profile_data.get("completed_courses") or []),
        "locked_sections": len(sched["locked_section_ids"]),
        "busy_slots": len(sched.get("busy_slots") or []),
    }


def export_student_profile(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
) -> dict[str, Any]:
    """将数据库中某成员的实时状态导出为完全符合 Model 3 契约的便携式 JSON。"""
    plan = plan_repo.get_plan(conn, plan_id)
    if plan is None:
        raise ImportPlanNotFoundError(f"共享计划不存在: {plan_id}")

    members = plan_repo.list_plan_members(conn, plan_id)
    mem = next((m for m in members if m["member_id"] == member_id), None)
    if mem is None:
        raise LookupError(f"成员 {member_id} 不属于共享计划 {plan_id}")

    completed = plan_repo.list_member_completed_courses(conn, plan_id, member_id=member_id)
    locks = plan_repo.list_member_locked_sections(conn, plan_id, member_id=member_id)
    busy = plan_repo.list_member_busy_slots(conn, plan_id, member_id=member_id)

    exported = {
        "schema_version": "1.0",
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "profile": {
            "member_key": mem["member_id"],
            "nickname": mem["nickname"],
            "degree_level": mem["degree_level"],
            "college": mem.get("college"),
            "major_name": mem.get("major_name"),
            "cohort_year": mem.get("cohort_year"),
        },
        "academic_rules": {
            "rule_template_id": mem.get("rule_template_id"),
            "custom_rules": mem.get("custom_rules") or [],
            "rule_overrides": mem.get("rule_overrides") or [],
            "course_overrides": mem.get("course_overrides") or {},
        },
        "completed_courses": [
            {
                "code": c["course_code"],
                "name": c.get("course_name"),
                "credits": c["credits"],
                "score": c.get("score"),
                "passed": bool(c.get("passed", True)),
                "semester": c.get("semester"),
                "tags": c.get("tags") or [],
                "status": c.get("status", "completed"),
            }
            for c in completed
        ],
        "completed_milestones": mem.get("completed_milestones") or [],
        "schedule": {
            "semester": plan["semester"],
            "locked_section_ids": [lk["section_id"] for lk in locks],
            "wishlist_course_codes": mem.get("wishlist_course_codes") or [],
            "busy_slots": [
                {
                    "label": b["label"],
                    "weekday": int(b["weekday"]),
                    "start_period": int(b["start_period"]),
                    "end_period": int(b["end_period"]),
                    "weeks": [int(w) for w in b["weeks"]],
                    "hard": bool(b["hard"]),
                }
                for b in busy
            ],
        },
        "preferences": mem.get("preferences") or {},
    }
    return exported
