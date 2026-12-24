"""后端 REST API 路由层（全面承接 Model 1–5 契约，为里程碑 2 前端课表 UI 留出干净接口）。"""

from __future__ import annotations

import json

from flask import Blueprint, Response, flash, jsonify, redirect, render_template, request, url_for
import psycopg

from app.db import get_db, run_migrations
from app.repositories import plan_repo, rule_repo
from app.services.ai_advisor_service import ask_deepseek_advisor, is_deepseek_configured, parse_rules_with_ai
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
    add_member_busy_slot,
    add_plan_member,
    delete_member_busy_slot,
    get_plan_page_data,
    remove_plan_member,
    toggle_member_completed_course,
    toggle_member_lock,
    update_member_locks,
    update_member_rule_overrides,
    update_member_rule_template,
)
from app.services.student_profile_validator import StudentProfileValidationError
from app.services.schedule_version import ScheduleVersionError, parse_version

bp = Blueprint("planner", __name__)


@bp.errorhandler(ScheduleVersionError)
def schedule_version_error(exc):
    if request.endpoint == "planner.update_locks_form":
        return Response(str(exc), status=exc.status, mimetype="text/plain")
    return jsonify(ok=False, error=str(exc)), exc.status


# ============================================================================
# 服务端 HTML 页面与交互表单路由
# ============================================================================


@bp.get("/")
def index():
    """首页自动跳转至默认共享计划；若库未初始化则展示引导页。"""
    try:
        conn = get_db()
        plan_id = plan_repo.get_default_plan_id(conn)
        if plan_id:
            return redirect(url_for("planner.plan_detail", plan_id=plan_id))
        return render_template("setup_hint.html", db_connected=True, error_message=None)
    except psycopg.errors.UndefinedTable:
        return render_template("setup_hint.html", db_connected=True, error_message="PostgreSQL 已连接，但尚未执行建表迁移。")
    except psycopg.Error as exc:
        return render_template("setup_hint.html", db_connected=False, error_message=str(exc)), 503


@bp.post("/setup/init-demo")
def setup_init_demo():
    """在 PostgreSQL 已启动时一键执行迁移并按 Model 1-4 导入演示数据。"""
    try:
        conn = get_db()
        run_migrations(conn, reset=False)
        seed_demo_plan(conn)
        flash("已完成 PostgreSQL 建表迁移并导入演示数据（含培养方案规则、开课与评课快照）。", "success")
        return redirect(url_for("planner.plan_detail", plan_id="demo-plan"))
    except psycopg.Error as exc:
        return render_template("setup_hint.html", db_connected=False, error_message=str(exc)), 503


@bp.get("/plans/<plan_id>")
def plan_detail(plan_id: str):
    """展示选课工作台：搜索筛选、培养方案学分进度、已选与自定占位及 13 节周课表。"""
    selected_course = request.args.get("course")
    search_query = request.args.get("q")
    department = request.args.get("dept")
    education_level = request.args.get("level")
    try:
        limit = int(request.args.get("limit") or 30)
    except ValueError:
        limit = 30
    active_member_id = (request.args.get("member") or "").strip() or None
    try:
        conn = get_db()
        page_data = get_plan_page_data(
            conn,
            plan_id=plan_id,
            selected_course=selected_course,
            search_query=search_query,
            department=department,
            education_level=education_level,
            limit=limit,
        )
    except PlanNotFoundError as exc:
        return render_template("setup_hint.html", db_connected=True, error_message=str(exc)), 404
    except psycopg.errors.UndefinedTable:
        return render_template("setup_hint.html", db_connected=True, error_message="PostgreSQL 已连接，但尚未执行建表迁移。")
    except psycopg.Error as exc:
        return render_template("setup_hint.html", db_connected=False, error_message=str(exc)), 503

    members = page_data["members"]
    active_member = next((m for m in members if m["member_id"] == active_member_id), None) or (members[0] if members else None)
    return render_template(
        "plan_detail.html", active_member=active_member, advisor_online=is_deepseek_configured(), **page_data
    )


@bp.post("/plans/<plan_id>/locks")
def update_locks_form(plan_id: str):
    """表单提交某成员的锁定班次更新（Model 4 事务 T1：单事务提交或失败回滚）。"""
    member_id = (request.form.get("member_id") or "").strip()
    section_ids = request.form.getlist("section_ids")
    course_param = request.form.get("course") or None

    conn = get_db()
    try:
        saved = update_member_locks(
            conn, plan_id, member_id, section_ids,
            expected_version=parse_version(request.form.get("expected_version"), text=True),
        )
        saved_ids = saved["locked_section_ids"]
        summary_txt = ", ".join(saved_ids) if saved_ids else "（无锁定班次）"
        flash(f"已保存成员 {member_id} 的锁定班次：{summary_txt}", "success")
    except PlanNotFoundError as exc:
        flash(str(exc), "error")
        return redirect(url_for("planner.index"))
    except (PlanError, psycopg.Error) as exc:
        flash(f"改课失败，事务已完整回滚，原锁定记录未受影响：{exc}", "error")

    return redirect(url_for("planner.plan_detail", plan_id=plan_id, course=course_param))


@bp.post("/plans/<plan_id>/reset-demo")
def reset_demo(plan_id: str):
    """重置为初始演示数据（甲 085410 人工智能 × 乙 085404 计算机技术）。"""
    conn = get_db()
    try:
        seed_demo_plan(conn)
        flash("已重置为初始演示状态（甲锁定 CS201-01 + 周三组会占位，乙暂无锁课）。", "success")
    except psycopg.Error as exc:
        flash(f"重置演示数据失败：{exc}", "error")
    return redirect(url_for("planner.plan_detail", plan_id=plan_id))


@bp.get("/plans/<plan_id>/members/<member_id>/download")
def download_member_profile(plan_id: str, member_id: str):
    """一键下载成员的 Model 3 StudentProfile JSON 文件，便于 QQ/微信发给好友联合选课。"""
    conn = get_db()
    try:
        profile_json = export_student_profile(conn, plan_id, member_id)
    except LookupError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404

    payload = json.dumps(profile_json, ensure_ascii=False, indent=2)
    return Response(
        payload,
        mimetype="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="student-profile-{plan_id}-{member_id}.json"'
        },
    )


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


@bp.get("/api/plans/<plan_id>/members/<member_id>/locks")
def api_member_locks(plan_id: str, member_id: str):
    schedule = plan_repo.get_member_schedule(get_db(), plan_id, member_id)
    if schedule is None:
        return jsonify(ok=False, error="计划或成员不存在"), 404
    response = jsonify(ok=True, plan_id=plan_id, member_id=member_id, **schedule)
    response.cache_control.no_store = True
    return response


@bp.post("/api/plans/<plan_id>/locks")
def api_update_locks(plan_id: str):
    """Model 4 事务 T1：单事务原子更新某成员锁定班次，失败自动回滚。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, error="JSON object required"), 400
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
            expected_version=parse_version(payload.get("expected_version")),
        )
        return jsonify({"ok": True, "plan_id": plan_id, "member_id": member_id, **saved})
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
        raw_version = request.headers.get("X-Schedule-Version")
        version = parse_version(raw_version, text=True) if raw_version is not None else None
        result = import_student_profile(conn, plan_id, member_id, payload, expected_version=version)
        return jsonify({"ok": True, **result})
    except ImportPlanNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (StudentProfileValidationError, ValueError, psycopg.Error) as exc:
        return jsonify({"ok": False, "rolled_back": True, "error": str(exc)}), 400


@bp.post("/api/plans/<plan_id>/ai-advice")
def api_ai_advice(plan_id: str):
    """Model 5B：基于 PostgreSQL 实测候选与评课口碑的防幻觉选课顾问接口。"""
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify(ok=False, error="请提交 JSON 对象"), 400
    question = str(payload.get("question") or "")
    if len(question) > 600:
        return jsonify(ok=False, error="问题请控制在 600 字内"), 400
    if not isinstance(payload.get("local_only", False), bool):
        return jsonify(ok=False, error="local_only 必须为布尔值"), 400
    try:
        limit = int(payload.get("limit", 30))
    except (ValueError, TypeError, OverflowError):
        return jsonify(ok=False, error="limit 必须为整数"), 400
    if any(not isinstance(payload.get(k, ""), (str, type(None))) for k in ("course", "q", "dept", "level")):
        return jsonify(ok=False, error="筛选参数必须为文本"), 400
    visible = payload.get("section_ids")
    if visible is not None and (not isinstance(visible, list) or not all(isinstance(s, str) for s in visible)):
        return jsonify(ok=False, error="section_ids 必须为班次号数组"), 400
    course_param = payload.get("course") or None
    api_key = str(payload.get("api_key") or "").strip() or None

    conn = get_db()
    try:
        contract = ask_deepseek_advisor(
            conn,
            plan_id=plan_id,
            question=question,
            selected_course=course_param,
            search_query=payload.get("q"),
            department=payload.get("dept"),
            education_level=payload.get("level"),
            limit=limit,
            section_ids=visible,
            local_only=payload.get("local_only", False),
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


@bp.post("/api/plans/<plan_id>/members/<member_id>/locks/toggle")
def api_toggle_member_lock(plan_id: str, member_id: str):
    """一键加入/退选单个班次（课程卡片与课表色块直接调用）。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, error="JSON object required"), 400
    section_id = str(payload.get("section_id") or "").strip()
    action = payload.get("action")
    if not section_id:
        return jsonify({"ok": False, "error": "section_id is required"}), 400
    conn = get_db()
    try:
        res = toggle_member_lock(
            conn, plan_id, member_id, section_id, action=action,
            expected_version=parse_version(payload.get("expected_version")),
        )
        return jsonify({"ok": True, **res})
    except (PlanNotFoundError, MemberNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, psycopg.Error) as exc:
        return jsonify({"ok": False, "rolled_back": True, "error": str(exc)}), 400


@bp.post("/api/plans/<plan_id>/members/<member_id>/completed/toggle")
def api_toggle_completed_course(plan_id: str, member_id: str):
    """一键标记/取消标记已修课程。"""
    payload = request.get_json(silent=True) or {}
    course_code = str(payload.get("course_code") or "").strip()
    if not course_code:
        return jsonify({"ok": False, "error": "course_code is required"}), 400
    conn = get_db()
    try:
        res = toggle_member_completed_course(
            conn,
            plan_id,
            member_id,
            course_code,
            course_name=payload.get("course_name"),
            credits=payload.get("credits"),
            action=payload.get("action"),
        )
        return jsonify({"ok": True, **res})
    except (PlanNotFoundError, MemberNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, psycopg.Error) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.post("/api/plans/<plan_id>/members/<member_id>/template")
def api_update_member_template(plan_id: str, member_id: str):
    """切换成员绑定的培养方案规则模板。"""
    payload = request.get_json(silent=True) or {}
    tpl_id = payload.get("rule_template_id") or None
    nickname = payload.get("nickname")
    conn = get_db()
    try:
        updated = update_member_rule_template(conn, plan_id, member_id, tpl_id, nickname=nickname)
        return jsonify({"ok": True, **updated})
    except (PlanNotFoundError, MemberNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, psycopg.Error) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.post("/api/plans/<plan_id>/members/<member_id>/rule-overrides")
def api_update_member_rule_overrides(plan_id: str, member_id: str):
    """保存成员个人学分下限/上限微调（写入 plan_members.rule_overrides）。"""
    payload = request.get_json(silent=True) or {}
    overrides = payload.get("rule_overrides")
    if not isinstance(overrides, list):
        return jsonify({"ok": False, "error": "rule_overrides (list) is required"}), 400
    conn = get_db()
    try:
        saved = update_member_rule_overrides(conn, plan_id, member_id, overrides)
        return jsonify({"ok": True, "rule_overrides": saved})
    except (PlanNotFoundError, MemberNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, ValueError, psycopg.Error) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.post("/api/plans/<plan_id>/members")
def api_add_plan_member(plan_id: str):
    """向当前工作台添加一位共同选课好友（支持直接新建或传入 StudentProfile JSON）。"""
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        if isinstance(payload.get("profile_json"), dict):
            existing = plan_repo.list_plan_members(conn, plan_id)
            used_ids = {m["member_id"] for m in existing}
            new_id = next((ch for ch in "ABCDEFGHIJKLMN" if ch not in used_ids), f"M{len(existing) + 1}")
            res = import_student_profile(conn, plan_id, new_id, payload["profile_json"])
            return jsonify({"ok": True, **res})
        nickname = str(payload.get("nickname") or "").strip()
        tpl_id = str(payload.get("rule_template_id") or "").strip() or None
        created = add_plan_member(conn, plan_id, nickname=nickname, rule_template_id=tpl_id)
        return jsonify({"ok": True, **created})
    except (PlanNotFoundError, ImportPlanNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, StudentProfileValidationError, ValueError, psycopg.Error) as exc:
        return jsonify({"ok": False, "rolled_back": True, "error": str(exc)}), 400


@bp.delete("/api/plans/<plan_id>/members/<member_id>")
def api_remove_plan_member(plan_id: str, member_id: str):
    """移除一位好友（至少保留 1 位当前用户）。"""
    conn = get_db()
    try:
        remove_plan_member(conn, plan_id, member_id)
        return jsonify({"ok": True, "removed_member_id": member_id})
    except (PlanNotFoundError, MemberNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, psycopg.Error) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.post("/api/plans/<plan_id>/members/<member_id>/busy-slots")
def api_add_busy_slot(plan_id: str, member_id: str):
    """添加个人自定义占位时段。"""
    payload = request.get_json(silent=True) or {}
    conn = get_db()
    try:
        slot = add_member_busy_slot(
            conn,
            plan_id,
            member_id,
            label=str(payload.get("label") or ""),
            weekday=int(payload.get("weekday", 1)),
            start_period=int(payload.get("start_period", 1)),
            end_period=int(payload.get("end_period", 2)),
            weeks=payload.get("weeks") or list(range(1, 17)),
            hard=bool(payload.get("hard", True)),
        )
        return jsonify({"ok": True, "slot": slot})
    except (PlanNotFoundError, MemberNotFoundError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404
    except (PlanError, ValueError, psycopg.Error) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.delete("/api/plans/<plan_id>/members/<member_id>/busy-slots/<int:slot_id>")
def api_delete_busy_slot(plan_id: str, member_id: str, slot_id: int):
    """删除个人自定义占位时段。"""
    conn = get_db()
    try:
        delete_member_busy_slot(conn, plan_id, member_id, slot_id)
        return jsonify({"ok": True, "deleted_slot_id": slot_id})
    except PlanNotFoundError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 404


@bp.post("/api/demo/reset")
def api_reset_demo():
    """重建演示数据（按 Model 1–4 链路导入）。"""
    conn = get_db()
    stats = seed_demo_plan(conn)
    return jsonify({"ok": True, **stats})
