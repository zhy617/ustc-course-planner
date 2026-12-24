"""共同候选班次判定、学分缺口贡献计算、评课口碑拼装与分组诊断服务（衔接 Model 1–4）。"""

from __future__ import annotations

from typing import Any

import psycopg

from app.repositories import catalog_repo, plan_repo, rule_repo
from app.services.conflict_service import detect_member_conflicts, format_meetings_summary
from app.services.rule_audit_service import audit_student_credits, evaluate_candidate_credit_impact

ELIGIBILITY_LABELS: dict[str, str] = {
    "allowed": "允许选修",
    "denied": "明确禁报",
    "unknown": "资格待核实",
}

STATUS_LABELS: dict[str, str] = {
    "available": "可共同选修",
    "pending": "资格待核实",
    "blocked": "存在冲突或禁报",
}


def _resolve_eligibility(
    rules_index: dict[tuple[str, str, str | None], dict[str, Any]],
    template_id: str | None,
    course_code: str,
    section_id: str,
) -> dict[str, Any]:
    """按 班次级覆盖 > 课程级规则 > 未收录(unknown) 解析报名资格。"""
    if not template_id:
        return {
            "status": "unknown",
            "source_id": None,
            "source_title": None,
            "rule_detail": "成员尚未绑定培养方案模板，无法自动判定报名资格",
            "verified_at": None,
        }

    rule = rules_index.get((template_id, course_code, section_id))
    if rule is None:
        rule = rules_index.get((template_id, course_code, None))
    if rule is None:
        return {
            "status": "unknown",
            "source_id": None,
            "source_title": None,
            "rule_detail": "尚未收录该专业在此课程/班次的报名规则依据",
            "verified_at": None,
        }
    return {
        "status": rule["eligibility_status"],
        "source_id": rule["source_id"],
        "source_title": rule.get("source_title"),
        "rule_detail": rule.get("rule_detail") or "",
        "verified_at": str(rule["verified_at"]) if rule.get("verified_at") else None,
    }


def _match_review_for_section(
    reviews_map: dict[tuple[str, str], dict[str, Any]],
    course_code: str,
    instructors: list[str],
) -> dict[str, Any] | None:
    """按 (course_code, instructor_name) 精确匹配评课社区记录，绝不拿无关教师评分顶替。"""
    for teacher in instructors:
        hit = reviews_map.get((course_code, teacher))
        if hit is not None:
            return hit
    return None


def _compute_preference_warnings(
    sec: dict[str, Any],
    preferences: dict[str, Any],
    review: dict[str, Any] | None,
    soft_conflicts: list[dict[str, Any]],
) -> list[str]:
    """根据成员个人偏好生成非阻塞软提醒（不把班次误判为 blocked）。"""
    warnings: list[str] = []
    if preferences.get("avoid_early_8am"):
        if any(int(m["start_period"]) == 1 for m in (sec.get("meetings") or [])):
            warnings.append("早八提醒（含第 1 节）")

    pref_campuses = preferences.get("preferred_campuses") or []
    if pref_campuses and sec.get("campus") and sec["campus"] not in pref_campuses:
        warnings.append(f"非首选校区（开课于 {sec['campus']}）")

    min_score = preferences.get("min_icourse_score")
    if min_score is not None and review and review.get("icourse_score") is not None:
        if float(review["icourse_score"]) < float(min_score):
            warnings.append(f"评课 {review['icourse_score']:.1f} 低于设定底线 {float(min_score):.1f}")

    for sc in soft_conflicts:
        warnings.append(sc["summary"])

    return warnings


def compute_plan_member_audits(
    conn: psycopg.Connection,
    plan_id: str,
    members: list[dict[str, Any]] | None = None,
    *,
    completed_courses: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, dict[str, Any] | None], dict[str, dict[str, Any] | None]]:
    """批量加载计划各成员的规则模板包，并实时计算每个成员的学分审计结果。"""
    plan_members = members if members is not None else plan_repo.list_plan_members(conn, plan_id)
    if completed_courses is None:
        completed_courses = plan_repo.list_member_completed_courses(conn, plan_id)
    completed_by_member: dict[str, list[dict[str, Any]]] = {m["member_id"]: [] for m in plan_members}
    for row in completed_courses:
        completed_by_member.setdefault(row["member_id"], []).append(row)

    template_cache: dict[str, dict[str, Any] | None] = {}
    bundles_by_member: dict[str, dict[str, Any] | None] = {}
    audits_by_member: dict[str, dict[str, Any] | None] = {}

    for mem in plan_members:
        mid = mem["member_id"]
        tpl_id = mem.get("rule_template_id")
        if tpl_id:
            if tpl_id not in template_cache:
                template_cache[tpl_id] = rule_repo.get_rule_template_bundle(conn, tpl_id)
            bundle = template_cache[tpl_id]
        else:
            bundle = None

        bundles_by_member[mid] = bundle
        if bundle is not None:
            audits_by_member[mid] = audit_student_credits(
                bundle,
                member_key=mid,
                nickname=mem["nickname"],
                completed_courses=completed_by_member.get(mid, []),
                completed_milestones=mem.get("completed_milestones") or [],
                rule_overrides=mem.get("rule_overrides") or [],
                custom_rules=mem.get("custom_rules") or [],
                course_overrides=mem.get("course_overrides") or {},
            )
        else:
            audits_by_member[mid] = None

    return bundles_by_member, audits_by_member


def list_candidates(
    conn: psycopg.Connection,
    plan_id: str,
    course_code: str | None = None,
    *,
    search_query: str | None = None,
    department: str | None = None,
    education_level: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    members: list[dict[str, Any]] | None = None,
    bundles_by_member: dict[str, dict[str, Any] | None] | None = None,
    audits_by_member: dict[str, dict[str, Any] | None] | None = None,
) -> list[dict[str, Any]]:
    """按班次计算全体成员的学分缺口贡献、报名资格、时间/占位冲突、评课口碑及综合状态。"""
    plan = plan_repo.get_plan(conn, plan_id)
    if plan is None:
        raise KeyError(f"共享计划不存在: {plan_id}")

    plan_members = members if members is not None else plan_repo.list_plan_members(conn, plan_id)
    sections = catalog_repo.list_sections_with_meetings(
        conn,
        semester=plan["semester"],
        course_code=course_code,
        search_query=search_query,
        department=department,
        education_level=education_level,
        limit=limit,
        offset=offset,
    )
    if not sections:
        return []

    if bundles_by_member is None or audits_by_member is None:
        bundles_by_member, audits_by_member = compute_plan_member_audits(conn, plan_id, plan_members)

    all_locks = plan_repo.list_member_locked_sections(conn, plan_id)
    locks_by_member: dict[str, list[dict[str, Any]]] = {m["member_id"]: [] for m in plan_members}
    for lk in all_locks:
        locks_by_member.setdefault(lk["member_id"], []).append(lk)

    all_busy = plan_repo.list_member_busy_slots(conn, plan_id)
    busy_by_member: dict[str, list[dict[str, Any]]] = {m["member_id"]: [] for m in plan_members}
    for b in all_busy:
        busy_by_member.setdefault(b["member_id"], []).append(b)

    return build_candidates(
        conn, sections, plan_members, locks_by_member=locks_by_member, busy_by_member=busy_by_member,
        bundles_by_member=bundles_by_member, audits_by_member=audits_by_member,
    )


def build_candidates(
    conn: psycopg.Connection,
    sections: list[dict[str, Any]],
    plan_members: list[dict[str, Any]],
    *,
    locks_by_member: dict[str, list[dict[str, Any]]],
    busy_by_member: dict[str, list[dict[str, Any]]],
    bundles_by_member: dict[str, dict[str, Any] | None],
    audits_by_member: dict[str, dict[str, Any] | None],
) -> list[dict[str, Any]]:
    """用本次请求已加载的班次与成员课表计算候选，仅补查资格和评课。"""
    if not sections:
        return []

    template_ids = list({m["rule_template_id"] for m in plan_members if m.get("rule_template_id")})
    course_codes = list({s["course_code"] for s in sections})

    elig_rows = catalog_repo.list_eligibility_rules(conn, template_ids, course_codes)
    elig_index: dict[tuple[str, str, str | None], dict[str, Any]] = {
        (r["template_id"], r["course_code"], r["section_id"]): r for r in elig_rows
    }

    reviews_map = catalog_repo.list_course_reviews(conn, course_codes)

    candidates: list[dict[str, Any]] = []
    for sec in sections:
        review = _match_review_for_section(reviews_map, sec["course_code"], sec["instructors"])
        member_results: list[dict[str, Any]] = []
        has_blocked = False
        missing_schedule = not sec["meetings"]
        block_reasons: list[str] = []
        pending_reasons: list[str] = []

        for mem in plan_members:
            mid = mem["member_id"]
            short_name = mem["short_name"]
            tpl_id = mem.get("rule_template_id")

            credit_impact = evaluate_candidate_credit_impact(
                bundles_by_member.get(mid),
                audits_by_member.get(mid),
                sec,
                rule_overrides=mem.get("rule_overrides"),
                custom_rules=mem.get("custom_rules"),
                course_overrides=mem.get("course_overrides"),
            )

            elig = _resolve_eligibility(elig_index, tpl_id, sec["course_code"], sec["section_id"])
            elig_status = elig["status"]

            member_locks = locks_by_member.get(mid, [])
            member_busy = busy_by_member.get(mid, [])
            already_locked = any(lk["section_id"] == sec["section_id"] for lk in member_locks)
            all_conflicts = detect_member_conflicts(sec, member_locks, member_busy)
            hard_conflicts = [cf for cf in all_conflicts if cf["hard"]]
            soft_conflicts = [cf for cf in all_conflicts if not cf["hard"]]

            pref_warnings = _compute_preference_warnings(sec, mem.get("preferences") or {}, review, soft_conflicts)

            if hard_conflicts or elig_status == "denied":
                has_blocked = True
                if elig_status == "denied":
                    detail = f"（{elig['rule_detail']}）" if elig["rule_detail"] else ""
                    block_reasons.append(f"{short_name}禁报{detail}")
                for cf in hard_conflicts:
                    block_reasons.append(f"{short_name}{cf['summary']}")
            elif elig_status != "allowed":
                pending_reasons.append(f"{short_name}缺少报名资格依据")

            can_take_individually = not missing_schedule and not hard_conflicts and elig_status == "allowed"

            member_results.append(
                {
                    "member_id": mid,
                    "display_name": mem["nickname"],
                    "short_name": short_name,
                    "major_name": mem.get("major_name") or mem.get("college") or "",
                    "rule_template_id": tpl_id,
                    "credit_module": credit_impact["credit_module"],
                    "credit_module_display": credit_impact["credit_label"],
                    "credit_source": mem.get("rule_source_id") or tpl_id,
                    "credit_impact": credit_impact,
                    "eligibility": elig_status,
                    "eligibility_display": ELIGIBILITY_LABELS.get(elig_status, elig_status),
                    "eligibility_source": elig["source_id"],
                    "eligibility_source_title": elig["source_title"],
                    "eligibility_detail": elig["rule_detail"],
                    "conflicts": hard_conflicts,
                    "soft_conflicts": soft_conflicts,
                    "preference_warnings": pref_warnings,
                    "already_locked": already_locked,
                    "can_take_individually": can_take_individually,
                }
            )

        if missing_schedule:
            pending_reasons.append("缺少上课时段，请向教务核对周次和节次")

        if has_blocked:
            status = "blocked"
            status_reason = "；".join(block_reasons)
        elif pending_reasons:
            status = "pending"
            status_reason = "；".join(pending_reasons)
        else:
            status = "available"
            status_reason = "全体成员报名资格允许且与已锁课表及强冲突占位均无重叠"

        candidates.append(
            {
                "section_id": sec["section_id"],
                "semester": sec["semester"],
                "course_code": sec["course_code"],
                "course_name": sec["course_name"],
                "credits": sec["credits"],
                "section_no": sec["section_no"],
                "instructors": sec["instructors"],
                "instructor_name": sec["instructor_name"],
                "campus": sec.get("campus") or "待定",
                "meetings": sec["meetings"],
                "meetings_display": format_meetings_summary(sec["meetings"]),
                "status": status,
                "status_display": "时段待核实" if status == "pending" and missing_schedule else STATUS_LABELS[status],
                "status_reason": status_reason,
                "review": review,
                "members": member_results,
            }
        )

    return candidates


def summarize_candidate_groups(
    candidates: list[dict[str, Any]],
    members: list[dict[str, Any]],
) -> dict[str, Any]:
    """按 available / pending / blocked 分组，并诊断‘各自有可选班次却无法同修同一班’的情形。"""
    grouped: dict[str, list[dict[str, Any]]] = {
        "available": [],
        "pending": [],
        "blocked": [],
    }
    for cand in candidates:
        grouped[cand["status"]].append(cand)

    individual_options: list[dict[str, Any]] = []
    for mem in members:
        mid = mem["member_id"]
        feasible_ids: list[str] = []
        for cand in candidates:
            m_entry = next((m for m in cand["members"] if m["member_id"] == mid), None)
            if m_entry and m_entry["can_take_individually"]:
                feasible_ids.append(cand["section_id"])
        individual_options.append(
            {
                "member_id": mid,
                "short_name": mem["short_name"],
                "display_name": mem["nickname"],
                "section_ids": feasible_ids,
            }
        )

    all_have_individual = bool(members) and all(bool(item["section_ids"]) for item in individual_options)
    no_common_available = len(grouped["available"]) == 0 and len(grouped["pending"]) == 0
    divergence_notice: str | None = None
    if all_have_individual and no_common_available and candidates:
        parts = [f"{item['short_name']} 可选 {', '.join(item['section_ids'])}" for item in individual_options]
        divergence_notice = (
            f"各自仍有不冲突班次（{'；'.join(parts)}），"
            "但可行班次完全错开，当前没有两人能共同进入的同一班次。"
        )

    return {
        "grouped": grouped,
        "counts": {k: len(v) for k, v in grouped.items()},
        "individual_options": individual_options,
        "divergence_notice": divergence_notice,
    }
