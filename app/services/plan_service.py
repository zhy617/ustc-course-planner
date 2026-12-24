"""共享计划视图组装与改课显式 ACID 事务编排服务（Model 4 事务 T1）。"""

from __future__ import annotations

from typing import Any

import psycopg

from app.db import transaction
from app.repositories import catalog_repo, plan_repo
from app.services.candidate_service import (
    build_candidates,
    compute_plan_member_audits,
    summarize_candidate_groups,
)
from app.services.conflict_service import format_meetings_summary
from app.services.schedule_version import check_version


class PlanError(Exception):
    """共享计划业务异常基类。"""


class PlanNotFoundError(PlanError):
    """指定的共享计划不存在。"""


class MemberNotFoundError(PlanError):
    """指定的成员不属于该共享计划。"""


class CrossSemesterLockError(PlanError):
    """尝试锁定的班次与共享计划不在同一学期。"""


def _check_schedule(
    conn: psycopg.Connection, plan_id: str, member_id: str, expected_version: int | None,
) -> dict[str, Any]:
    # 必须在取得计划行锁后读取，等待中的客户端此时才能看见先前写者已提交的版本。
    schedule = plan_repo.get_member_schedule(conn, plan_id, member_id)
    if schedule is None:
        raise MemberNotFoundError(f"成员 {member_id} 不属于计划 {plan_id}")
    if expected_version is not None:
        check_version(schedule["schedule_version"], expected_version)
    return schedule


def update_member_locks(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    section_ids: list[str],
    *,
    deduplicate: bool = True,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Model 4 事务 T1：在单个 PostgreSQL 显式事务中原子替换某成员的锁定班次集合。

    事务步骤：
    1. SELECT ... FROM shared_plans p ... FOR UPDATE OF p 加行级排他锁；
    2. 校验成员归属和客户端版本（内部无客户端快照的调用可省略）；
    3. DELETE 该成员原有锁定记录；
    4. 逐条 INSERT 新锁定班次（PG 原生外键/唯一约束把关，并校验学期一致）；
    5. 更新 shared_plans.updated_at；任一步失败自动 ROLLBACK。
    """
    normalized_ids: list[str] = []
    seen: set[str] = set()
    for raw in section_ids:
        sid = raw.strip()
        if not sid:
            continue
        if deduplicate:
            if sid in seen:
                continue
            seen.add(sid)
        normalized_ids.append(sid)

    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")

        _check_schedule(conn, plan_id, member_id, expected_version)

        plan_repo.delete_member_locks(conn, plan_id, member_id)

        for sec_id in normalized_ids:
            plan_repo.insert_member_lock(conn, plan_id, member_id, sec_id)
            sec_semester = plan_repo.get_section_semester(conn, sec_id)
            if sec_semester != plan["semester"]:
                raise CrossSemesterLockError(
                    f"班次 {sec_id} 属于学期 {sec_semester}，与计划学期 {plan['semester']} 不一致"
                )

        version = plan_repo.advance_schedule_version(conn, plan_id, member_id)
        plan_repo.touch_plan_updated_at(conn, plan_id)

    return {"locked_section_ids": normalized_ids, "schedule_version": version}


def toggle_member_lock(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    section_id: str,
    action: str | None = None,
    *,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """单事务原子切换某成员单个班次的选课/退选状态（供课程卡片与课表色块一键操作）。"""
    clean_sid = section_id.strip()
    if not clean_sid:
        raise PlanError("section_id 不能为空")

    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")

        schedule = _check_schedule(conn, plan_id, member_id, expected_version)
        current_locks = schedule["locked_section_ids"]
        currently_locked = clean_sid in current_locks
        target_action = action or ("remove" if currently_locked else "add")

        if target_action == "add" and not currently_locked:
            plan_repo.insert_member_lock(conn, plan_id, member_id, clean_sid)
            sec_semester = plan_repo.get_section_semester(conn, clean_sid)
            if sec_semester != plan["semester"]:
                raise CrossSemesterLockError(
                    f"班次 {clean_sid} 属于学期 {sec_semester}，与计划学期 {plan['semester']} 不一致"
                )
            now_locked = True
        elif target_action == "remove" and currently_locked:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM member_locked_sections WHERE plan_id = %s AND member_id = %s AND section_id = %s;",
                    (plan_id, member_id, clean_sid),
                )
            now_locked = False
        else:
            now_locked = currently_locked

        if now_locked != currently_locked:
            plan_repo.advance_schedule_version(conn, plan_id, member_id)
            plan_repo.touch_plan_updated_at(conn, plan_id)
            schedule = plan_repo.get_member_schedule(conn, plan_id, member_id)

    return {"section_id": clean_sid, "locked": now_locked, **schedule}


def toggle_member_completed_course(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    course_code: str,
    *,
    course_name: str | None = None,
    credits: float | None = None,
    action: str | None = None,
) -> dict[str, Any]:
    """一键标记/取消标记某成员的已修课程，实时影响学分进度审计。"""
    clean_code = course_code.strip()
    if not clean_code:
        raise PlanError("course_code 不能为空")

    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")

        members = plan_repo.list_plan_members(conn, plan_id)
        if member_id not in {m["member_id"] for m in members}:
            raise MemberNotFoundError(f"成员 {member_id} 不属于计划 {plan_id}")

        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM member_completed_courses WHERE plan_id = %s AND member_id = %s AND course_code = %s;",
                (plan_id, member_id, clean_code),
            )
            exists = cur.fetchone() is not None
            target_action = action or ("remove" if exists else "add")

            if target_action == "add" and not exists:
                if course_name is None or credits is None:
                    cur.execute("SELECT course_name, credits::FLOAT AS credits FROM courses WHERE course_code = %s;", (clean_code,))
                    row = cur.fetchone()
                    if row:
                        course_name = course_name or row["course_name"]
                        credits = credits if credits is not None else float(row["credits"])
                cur.execute(
                    """
                    INSERT INTO member_completed_courses (plan_id, member_id, course_code, course_name, credits, passed, status)
                    VALUES (%s, %s, %s, %s, %s, TRUE, 'completed');
                    """,
                    (plan_id, member_id, clean_code, course_name or clean_code, float(credits or 0.0)),
                )
                now_completed = True
            elif target_action == "remove" and exists:
                cur.execute(
                    "DELETE FROM member_completed_courses WHERE plan_id = %s AND member_id = %s AND course_code = %s;",
                    (plan_id, member_id, clean_code),
                )
                now_completed = False
            else:
                now_completed = exists

        plan_repo.touch_plan_updated_at(conn, plan_id)

    return {"course_code": clean_code, "completed": now_completed}


def update_member_rule_template(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    rule_template_id: str | None,
    *,
    nickname: str | None = None,
) -> dict[str, Any]:
    """切换成员绑定的培养方案规则模板（Model 1）。"""
    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")

        with conn.cursor() as cur:
            if rule_template_id:
                cur.execute(
                    "SELECT template_id, college, major_name, degree_level FROM rule_templates WHERE template_id = %s AND is_abstract = FALSE;",
                    (rule_template_id,),
                )
                tpl = cur.fetchone()
                if tpl is None:
                    raise PlanError(f"未找到可用的培养方案模板: {rule_template_id}")
            else:
                tpl = None

            cur.execute(
                """
                UPDATE plan_members
                SET rule_template_id = %s,
                    college = COALESCE(%s, college),
                    major_name = COALESCE(%s, major_name),
                    degree_level = COALESCE(%s, degree_level),
                    nickname = COALESCE(%s, nickname)
                WHERE plan_id = %s AND member_id = %s
                RETURNING member_id, nickname, rule_template_id;
                """,
                (
                    rule_template_id,
                    tpl["college"] if tpl else None,
                    tpl["major_name"] if tpl else None,
                    tpl["degree_level"] if tpl else None,
                    nickname.strip() if nickname and nickname.strip() else None,
                    plan_id,
                    member_id,
                ),
            )
            updated = cur.fetchone()
            if updated is None:
                raise MemberNotFoundError(f"成员 {member_id} 不属于计划 {plan_id}")

        plan_repo.touch_plan_updated_at(conn, plan_id)
    return dict(updated)


def add_plan_member(
    conn: psycopg.Connection,
    plan_id: str,
    nickname: str,
    rule_template_id: str | None = None,
) -> dict[str, Any]:
    """向选课工作台添加一位成员或好友（免账号，允许暂不绑定培养方案模板）。"""
    clean_name = nickname.strip()
    if not clean_name:
        raise PlanError("昵称不能为空")

    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")

        existing = plan_repo.list_plan_members(conn, plan_id)
        used_ids = {m["member_id"] for m in existing}
        new_id = next((ch for ch in "ABCDEFGHIJKLMN" if ch not in used_ids), f"M{len(existing) + 1}")
        next_order = max((int(m.get("sort_order") or 0) for m in existing), default=0) + 1

        degree_level = "undergrad"
        college = None
        major_name = None
        tpl_id_val: str | None = None

        with conn.cursor() as cur:
            if rule_template_id and rule_template_id.strip():
                cur.execute(
                    "SELECT template_id, college, major_name, degree_level FROM rule_templates WHERE template_id = %s AND is_abstract = FALSE;",
                    (rule_template_id.strip(),),
                )
                tpl = cur.fetchone()
                if tpl is None:
                    raise PlanError(f"未找到可用的培养方案模板: {rule_template_id}")
                degree_level = tpl["degree_level"]
                college = tpl["college"]
                major_name = tpl["major_name"]
                tpl_id_val = tpl["template_id"]

            cur.execute(
                """
                INSERT INTO plan_members (
                    plan_id, member_id, nickname, degree_level, college, major_name,
                    rule_template_id, sort_order
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING member_id, nickname, rule_template_id;
                """,
                (
                    plan_id,
                    new_id,
                    clean_name,
                    degree_level,
                    college,
                    major_name,
                    tpl_id_val,
                    next_order,
                ),
            )
            created = dict(cur.fetchone())

        plan_repo.touch_plan_updated_at(conn, plan_id)
    return created


def update_member_rule_overrides(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    overrides: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """更新成员个人培养方案的学分下限/上限微调（写入 plan_members.rule_overrides）。"""
    import json as _json

    from math import isfinite

    clean_overrides: list[dict[str, Any]] = []
    for item in overrides:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("rule_id") or "").strip()
        if not rid:
            continue
        entry: dict[str, Any] = {"rule_id": rid}
        for key in ("min_credits", "max_credits", "min_courses", "max_courses"):
            val = item.get(key)
            if val is not None and str(val).strip() != "":
                if isinstance(val, bool) or not isinstance(val, (float, int, str)):
                    raise PlanError("门槛必须为数字")
                value = float(val)
                if not isfinite(value) or value < 0 or ("courses" in key and not value.is_integer()):
                    raise PlanError("门槛必须非负，门数必须为整数")
                entry[key] = value if "credits" in key else int(value)
        for metric in ("credits", "courses"):
            if entry.get(f"min_{metric}", 0) > entry.get(f"max_{metric}", float("inf")):
                raise PlanError("下限不能超过上限")
        if len(entry) > 1:
            clean_overrides.append(entry)

    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")
        members = plan_repo.list_plan_members(conn, plan_id)
        if member_id not in {m["member_id"] for m in members}:
            raise MemberNotFoundError(f"成员 {member_id} 不属于计划 {plan_id}")
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE plan_members SET rule_overrides = %s::jsonb WHERE plan_id = %s AND member_id = %s;",
                (_json.dumps(clean_overrides, ensure_ascii=False), plan_id, member_id),
            )
        plan_repo.touch_plan_updated_at(conn, plan_id)
    return clean_overrides


def remove_plan_member(conn: psycopg.Connection, plan_id: str, member_id: str) -> None:
    """移除共同选课好友（至少保留 1 位当前用户）。"""
    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")
        members = plan_repo.list_plan_members(conn, plan_id)
        if len(members) <= 1:
            raise PlanError("至少保留 1 位成员，无法删除最后一位")
        with conn.cursor() as cur:
            cur.execute("DELETE FROM plan_members WHERE plan_id = %s AND member_id = %s;", (plan_id, member_id))
            if cur.rowcount == 0:
                raise MemberNotFoundError(f"成员 {member_id} 不属于计划 {plan_id}")
        plan_repo.touch_plan_updated_at(conn, plan_id)


def add_member_busy_slot(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    *,
    label: str,
    weekday: int,
    start_period: int,
    end_period: int,
    weeks: list[int],
    hard: bool = True,
) -> dict[str, Any]:
    """添加个人自定义占位时段（如实验室组会）。"""
    clean_label = label.strip()
    if not clean_label:
        raise PlanError("占位名称不能为空")
    sorted_weeks = sorted({int(w) for w in weeks if 1 <= int(w) <= 30})
    if not sorted_weeks:
        raise PlanError("周次不能为空")

    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO member_busy_slots (
                    plan_id, member_id, label, weekday, start_period, end_period,
                    week_range, weeks, hard
                )
                VALUES (%s, %s, %s, %s, %s, %s, int4range(%s, %s, '[]'), %s::SMALLINT[], %s)
                RETURNING slot_id, label, weekday, start_period, end_period, weeks, hard;
                """,
                (
                    plan_id,
                    member_id,
                    clean_label,
                    int(weekday),
                    int(start_period),
                    int(end_period),
                    sorted_weeks[0],
                    sorted_weeks[-1],
                    sorted_weeks,
                    bool(hard),
                ),
            )
            slot = dict(cur.fetchone())
        plan_repo.touch_plan_updated_at(conn, plan_id)
    return slot


def delete_member_busy_slot(conn: psycopg.Connection, plan_id: str, member_id: str, slot_id: int) -> None:
    """删除个人自定义占位时段。"""
    with transaction(conn):
        plan = plan_repo.get_plan(conn, plan_id, for_update=True)
        if plan is None:
            raise PlanNotFoundError(f"未找到共享计划: {plan_id}")
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM member_busy_slots WHERE plan_id = %s AND member_id = %s AND slot_id = %s;",
                (plan_id, member_id, int(slot_id)),
            )
        plan_repo.touch_plan_updated_at(conn, plan_id)


def get_plan_page_data(
    conn: psycopg.Connection,
    plan_id: str,
    selected_course: str | None = None,
    search_query: str | None = None,
    *,
    department: str | None = None,
    education_level: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """组装选课工作台页面与接口所需的全部数据（零硬编码，全动态查询）。"""
    plan = plan_repo.get_plan(conn, plan_id)
    if plan is None:
        raise PlanNotFoundError(f"未找到共享计划: {plan_id}")

    members = plan_repo.list_plan_members(conn, plan_id)
    courses = catalog_repo.list_courses_for_semester(conn, plan["semester"])
    departments = catalog_repo.list_departments_for_semester(conn, plan["semester"])
    clean_query = (search_query or "").strip()
    clean_dept = (department or "").strip() or None
    clean_level = (education_level or "").strip() or None
    safe_limit = max(10, min(int(limit or 30), 200))

    if clean_query or clean_dept or clean_level:
        effective_course = None
        cand_limit: int | None = safe_limit + 1
    elif selected_course is None:
        effective_course = plan.get("target_course_code")
        cand_limit = (safe_limit + 1) if effective_course is None else None
    elif selected_course.upper() == "ALL":
        effective_course = None
        cand_limit = safe_limit + 1
    else:
        effective_course = selected_course
        cand_limit = None

    filtered_sections = catalog_repo.list_sections_with_meetings(
        conn,
        semester=plan["semester"],
        course_code=effective_course,
        search_query=clean_query or None,
        department=clean_dept,
        education_level=clean_level,
        limit=cand_limit,
    )
    # 单课程查询保留全部候选，锁课编辑器仍沿用原展示上限。
    editor_sections = filtered_sections if cand_limit is not None else filtered_sections[:safe_limit]
    for sec in editor_sections:
        sec["meetings_display"] = format_meetings_summary(sec["meetings"])

    locks = plan_repo.list_member_locked_sections(conn, plan_id)
    locks_by_member: dict[str, list[dict[str, Any]]] = {m["member_id"]: [] for m in members}
    locked_ids_by_member: dict[str, set[str]] = {m["member_id"]: set() for m in members}
    lock_editor_sections_map: dict[str, dict[str, Any]] = {s["section_id"]: s for s in editor_sections}
    for lk in locks:
        lk["meetings_display"] = format_meetings_summary(lk["meetings"])
        locks_by_member.setdefault(lk["member_id"], []).append(lk)
        locked_ids_by_member.setdefault(lk["member_id"], set()).add(lk["section_id"])
        lock_editor_sections_map.setdefault(lk["section_id"], lk)

    all_semester_sections = list(lock_editor_sections_map.values())

    busy_slots = plan_repo.list_member_busy_slots(conn, plan_id)
    busy_by_member: dict[str, list[dict[str, Any]]] = {m["member_id"]: [] for m in members}
    for b in busy_slots:
        busy_by_member.setdefault(b["member_id"], []).append(b)

    all_completed = plan_repo.list_member_completed_courses(conn, plan_id)
    bundles_by_member, audits_by_member = compute_plan_member_audits(
        conn, plan_id, members, completed_courses=all_completed
    )
    completed_codes_by_member: dict[str, set[str]] = {m["member_id"]: set() for m in members}
    completed_credits_by_member: dict[str, float] = {m["member_id"]: 0.0 for m in members}
    for row in all_completed:
        mid = row["member_id"]
        completed_codes_by_member.setdefault(mid, set()).add(row["course_code"])
        completed_credits_by_member[mid] = completed_credits_by_member.get(mid, 0.0) + float(row.get("credits") or 0.0)

    for mem in members:
        mid = mem["member_id"]
        mem_locks = locks_by_member.get(mid, [])
        mem["locked_sections"] = mem_locks
        mem["locked_section_ids"] = locked_ids_by_member.get(mid, set())
        mem["busy_slots"] = busy_by_member.get(mid, [])
        mem["credit_audit"] = audits_by_member.get(mid)
        # 页面编辑的是个人差异，保存时需要与原模板门槛比较。
        bundle = bundles_by_member.get(mid) or {}
        mem["rule_defaults"] = {rule["id"]: rule for rule in bundle.get("rules", [])}
        mem["completed_course_codes"] = completed_codes_by_member.get(mid, set())
        seen_c: dict[str, float] = {}
        for lk in mem_locks:
            seen_c[lk["course_code"]] = float(lk.get("credits") or 0.0)
        mem["selected_credits"] = round(sum(seen_c.values()), 1)
        mem["completed_credits"] = round(completed_credits_by_member.get(mid, 0.0), 1)

    from app.repositories import rule_repo as _rule_repo
    available_templates = _rule_repo.list_rule_templates(conn, include_abstract=False)

    raw_candidates = build_candidates(
        conn,
        filtered_sections,
        members,
        locks_by_member=locks_by_member,
        busy_by_member=busy_by_member,
        bundles_by_member=bundles_by_member,
        audits_by_member=audits_by_member,
    )
    has_more = bool(cand_limit is not None and len(raw_candidates) > safe_limit)
    candidates = raw_candidates[:safe_limit] if has_more else raw_candidates
    summary = summarize_candidate_groups(candidates, members)

    active_course_info = next(
        (c for c in courses if c["course_code"] == effective_course),
        None,
    )

    return {
        "plan": plan,
        "members": members,
        "available_templates": available_templates,
        "departments": departments,
        "selected_department": clean_dept or "",
        "selected_level": clean_level or "",
        "limit": safe_limit,
        "has_more": has_more,
        "audits_by_member": audits_by_member,
        "courses": courses[:120],
        "total_courses_count": len(courses),
        "selected_course": effective_course or "ALL",
        "search_query": clean_query,
        "active_course": active_course_info,
        "all_semester_sections": all_semester_sections,
        "candidates": candidates,
        "grouped_candidates": summary["grouped"],
        "candidate_counts": summary["counts"],
        "individual_options": summary["individual_options"],
        "divergence_notice": summary["divergence_notice"],
    }
