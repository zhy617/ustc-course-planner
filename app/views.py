"""后端 REST API 路由层（全面承接 Model 1–5 契约，为里程碑 2 前端课表 UI 留出干净接口）。"""

from __future__ import annotations

from flask import Blueprint, jsonify, request
import psycopg

from app.db import get_db
from app.repositories import plan_repo, rule_repo
from app.services.ai_advisor_service import ask_deepseek_advisor, parse_rules_with_ai
from app.services.candidate_service import (
    compute_plan_member_audits,
    list_candidates,
    summarize_candidate_groups,
)
from app.services.catalog_review_validator import CatalogReviewValidationError
from app.services.demo_seed import seed_demo_plan
from app.services.importers import (
    ImportPlanNotFoundError,
    export_student_profile,
    import_catalog_snapshot,
    import_review_snapshot,
    import_student_profile,
)
from app.services.plan_service import (
    MemberNotFoundError,
    PlanError,
    PlanNotFoundError,
    update_member_locks,
)
from app.services.student_profile_validator import StudentProfileValidationError

bp = Blueprint("planner", __name__)


@bp.get("/api/health")
def api_health():
    """健康检查：确认 Flask 与 PostgreSQL 连通状态。"""
    try:
        conn = get_db()
        with conn.cursor() as cur:
            cur.execute("SELECT version() AS pg_version;")
            row = cur.fetchone()
        return jsonify({"ok": True, "database": "connected", "pg_version": row["pg_version"]})
    except psycopg.Error as exc:
        return jsonify({"ok": False, "database": "disconnected", "error": str(exc)}), 503


@bp.get("/api/rules")
def api_list_rules():
    """列出数据库内已加载的全部社区培养方案规则模板（Model 1）。"""
    include_abstract = request.args.get("include_abstract", "false").lower() == "true"
    conn = get_db()
    templates = rule_repo.list_rule_templates(conn, include_abstract=include_abstract)
    return jsonify({"ok": True, "count": len(templates), "templates": templates})


@bp.get("/api/rules/<path:template_id>")
def api_get_rule(template_id: str):
    """读取单个展开后的培养方案规则包。"""
    conn = get_db()
    bundle = rule_repo.get_rule_template_bundle(conn, template_id)
    if bundle is None:
        return jsonify({"ok": False, "error": f"rule template not found: {template_id}"}), 404
    return jsonify({"ok": True, "rule_profile": bundle})


@bp.post("/api/import/catalog")
def api_import_catalog():
    """导入符合 Model 2A 契约的教务开课快照 JSON。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "JSON body required"}), 400
    conn = get_db()
    try:
        stats = import_catalog_snapshot(conn, payload)
        return jsonify({"ok": True, "imported": stats})
    except (CatalogReviewValidationError, psycopg.Error) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.post("/api/import/reviews")
def api_import_reviews():
    """导入符合 Model 2B 契约的评课社区快照 JSON。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "JSON body required"}), 400
    conn = get_db()
    try:
        count = import_review_snapshot(conn, payload)
        return jsonify({"ok": True, "imported_reviews": count})
    except (CatalogReviewValidationError, psycopg.Error) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.get("/api/plans/<plan_id>/audits")
def api_plan_audits(plan_id: str):
    """返回共享计划内每位成员的实时学分审计报告与缺口池。"""
    conn = get_db()
    plan = plan_repo.get_plan(conn, plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"plan not found: {plan_id}"}), 404
    _, audits = compute_plan_member_audits(conn, plan_id)
    return jsonify({"ok": True, "plan_id": plan_id, "audits": audits})


@bp.get("/api/plans/<plan_id>/candidates")
def api_list_candidates(plan_id: str):
    """返回共同候选班次判定 JSON（含学分贡献、资格、硬/软冲突、偏好提醒与评课口碑）。"""
    course_param = request.args.get("course")
    effective_course = None if (not course_param or course_param.upper() == "ALL") else course_param

    conn = get_db()
    plan = plan_repo.get_plan(conn, plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"plan not found: {plan_id}"}), 404

    members = plan_repo.list_plan_members(conn, plan_id)
    candidates = list_candidates(conn, plan_id=plan_id, course_code=effective_course, members=members)
    summary = summarize_candidate_groups(candidates, members)
    return jsonify(
        {
            "ok": True,
            "plan_id": plan_id,
            "semester": plan["semester"],
            "course": effective_course,
            "counts": summary["counts"],
            "individual_options": summary["individual_options"],
            "divergence_notice": summary["divergence_notice"],
            "candidates": candidates,
        }
    )


@bp.post("/api/plans/<plan_id>/locks")
def api_update_locks(plan_id: str):
    """Model 4 事务 T1：单事务原子更新某成员锁定班次，失败自动回滚。"""
    payload = request.get_json(silent=True) or {}
    member_id = str(payload.get("member_id") or "").strip()
    section_ids = payload.get("section_ids")
    if not member_id or not isinstance(section_ids, list):
        return jsonify({"ok": False, "error": "member_id and section_ids (list) are required"}), 400

    conn = get_db()
    try:
        saved = update_member_locks(
            conn,
            plan_id=plan_id,
            member_id=member_id,
            section_ids=[str(s) for s in section_ids],
            deduplicate=bool(payload.get("deduplicate", True)),
        )
        return jsonify({"ok": True, "plan_id": plan_id, "member_id": member_id, "locked_section_ids": saved})
    except (PlanNotFoundError, MemberNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, psycopg.Error) as exc:
        return jsonify({"ok": False, "rolled_back": True, "error": str(exc)}), 400


@bp.get("/api/plans/<plan_id>/members/<member_id>/export")
def api_export_member_profile(plan_id: str, member_id: str):
    """导出指定成员的便携式 Model 3 StudentProfile JSON，供好友 QQ/微信互传。"""
    conn = get_db()
    try:
        profile_json = export_student_profile(conn, plan_id, member_id)
        return jsonify(profile_json)
    except LookupError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404


@bp.post("/api/plans/<plan_id>/members/<member_id>/import")
def api_import_member_profile(plan_id: str, member_id: str):
    """Model 4 事务 T2：原子导入好友 StudentProfile JSON，失败整体回滚。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "StudentProfile JSON body required"}), 400
    conn = get_db()
    try:
        result = import_student_profile(conn, plan_id, member_id, payload)
        return jsonify({"ok": True, **result})
    except ImportPlanNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (StudentProfileValidationError, ValueError, psycopg.Error) as exc:
        return jsonify({"ok": False, "rolled_back": True, "error": str(exc)}), 400


@bp.post("/api/plans/<plan_id>/ai-advice")
def api_ai_advice(plan_id: str):
    """Model 5B：基于 PostgreSQL 实测候选与评课口碑的防幻觉选课顾问接口。"""
    payload = request.get_json(silent=True) or {}
    question = str(payload.get("question") or "")
    course_param = payload.get("course") or None
    api_key = str(payload.get("api_key") or "").strip() or None

    conn = get_db()
    try:
        contract = ask_deepseek_advisor(
            conn,
            plan_id=plan_id,
            question=question,
            selected_course=course_param,
            api_key_override=api_key,
        )
        status_code = 200 if contract["response"]["ok"] else 502
        return jsonify(contract), status_code
    except PlanNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except psycopg.Error as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503


@bp.post("/api/ai/parse-rules")
def api_ai_parse_rules():
    """Model 5A：将自然语言培养规则解析为待用户确认的结构化 rule_overrides 草案。"""
    payload = request.get_json(silent=True) or {}
    raw_text = str(payload.get("raw_text") or "")
    base_tpl = payload.get("base_rule_template_id") or None
    api_key = str(payload.get("api_key") or "").strip() or None

    try:
        contract = parse_rules_with_ai(
            raw_text,
            base_rule_template_id=base_tpl,
            api_key_override=api_key,
        )
        return jsonify(contract)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.post("/api/demo/reset")
def api_reset_demo():
    """重建演示数据（按 Model 1–4 链路导入）。"""
    conn = get_db()
    stats = seed_demo_plan(conn)
    return jsonify({"ok": True, **stats})
