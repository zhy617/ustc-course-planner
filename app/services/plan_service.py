"""共享计划视图组装与改课显式 ACID 事务编排服务（Model 4 事务 T1）。"""

from __future__ import annotations

from typing import Any

import psycopg

from app.db import transaction
from app.repositories import catalog_repo, plan_repo
from app.services.candidate_service import (
    compute_plan_member_audits,
    list_candidates,
    summarize_candidate_groups,
)
from app.services.conflict_service import format_meetings_summary


class PlanError(Exception):
    """共享计划业务异常基类。"""


class PlanNotFoundError(PlanError):
    """指定的共享计划不存在。"""


class MemberNotFoundError(PlanError):
    """指定的成员不属于该共享计划。"""


class CrossSemesterLockError(PlanError):
    """尝试锁定的班次与共享计划不在同一学期。"""


def update_member_locks(
    conn: psycopg.Connection,
    plan_id: str,
    member_id: str,
    section_ids: list[str],
    *,
    deduplicate: bool = True,
) -> list[str]:
    """Model 4 事务 T1：在单个 PostgreSQL 显式事务中原子替换某成员的锁定班次集合。

    事务步骤：
    1. SELECT ... FROM shared_plans p ... FOR UPDATE OF p 加行级排他锁；
    2. 校验成员归属；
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

        members = plan_repo.list_plan_members(conn, plan_id)
        valid_member_ids = {m["member_id"] for m in members}
        if member_id not in valid_member_ids:
            raise MemberNotFoundError(f"成员 {member_id} 不属于计划 {plan_id}")

        plan_repo.delete_member_locks(conn, plan_id, member_id)

        for sec_id in normalized_ids:
            plan_repo.insert_member_lock(conn, plan_id, member_id, sec_id)
            sec_semester = plan_repo.get_section_semester(conn, sec_id)
            if sec_semester != plan["semester"]:
                raise CrossSemesterLockError(
                    f"班次 {sec_id} 属于学期 {sec_semester}，与计划学期 {plan['semester']} 不一致"
                )

        plan_repo.touch_plan_updated_at(conn, plan_id)

    return normalized_ids


def get_plan_page_data(
    conn: psycopg.Connection,
    plan_id: str,
    selected_course: str | None = None,
) -> dict[str, Any]:
    """组装共享计划详情页与接口所需的全部数据（含学分审计、锁课、占位与候选判定）。"""
    plan = plan_repo.get_plan(conn, plan_id)
    if plan is None:
        raise PlanNotFoundError(f"未找到共享计划: {plan_id}")

    members = plan_repo.list_plan_members(conn, plan_id)
    courses = catalog_repo.list_courses_for_semester(conn, plan["semester"])
    all_semester_sections = catalog_repo.list_sections_with_meetings(conn, plan["semester"])
    for sec in all_semester_sections:
        sec["meetings_display"] = format_meetings_summary(sec["meetings"])

    if selected_course is None:
        effective_course = plan.get("target_course_code")
    elif selected_course.upper() == "ALL":
        effective_course = None
    else:
        effective_course = selected_course

    locks = plan_repo.list_member_locked_sections(conn, plan_id)
    locks_by_member: dict[str, list[dict[str, Any]]] = {m["member_id"]: [] for m in members}
    locked_ids_by_member: dict[str, set[str]] = {m["member_id"]: set() for m in members}
    for lk in locks:
        lk["meetings_display"] = format_meetings_summary(lk["meetings"])
        locks_by_member.setdefault(lk["member_id"], []).append(lk)
        locked_ids_by_member.setdefault(lk["member_id"], set()).add(lk["section_id"])

    busy_slots = plan_repo.list_member_busy_slots(conn, plan_id)
    busy_by_member: dict[str, list[dict[str, Any]]] = {m["member_id"]: [] for m in members}
    for b in busy_slots:
        busy_by_member.setdefault(b["member_id"], []).append(b)

    bundles_by_member, audits_by_member = compute_plan_member_audits(conn, plan_id, members)

    for mem in members:
        mid = mem["member_id"]
        mem["locked_sections"] = locks_by_member.get(mid, [])
        mem["locked_section_ids"] = locked_ids_by_member.get(mid, set())
        mem["busy_slots"] = busy_by_member.get(mid, [])
        mem["credit_audit"] = audits_by_member.get(mid)

    candidates = list_candidates(
        conn,
        plan_id=plan_id,
        course_code=effective_course,
        members=members,
        bundles_by_member=bundles_by_member,
        audits_by_member=audits_by_member,
    )
    summary = summarize_candidate_groups(candidates, members)

    active_course_info = next(
        (c for c in courses if c["course_code"] == effective_course),
        None,
    )

    return {
        "plan": plan,
        "members": members,
        "audits_by_member": audits_by_member,
        "courses": courses,
        "selected_course": effective_course or "ALL",
        "active_course": active_course_info,
        "all_semester_sections": all_semester_sections,
        "candidates": candidates,
        "grouped_candidates": summary["grouped"],
        "candidate_counts": summary["counts"],
        "individual_options": summary["individual_options"],
        "divergence_notice": summary["divergence_notice"],
    }
