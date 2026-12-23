"""Model 5 DeepSeek AI 顾问与自然语言规则解析服务（带防幻觉 Grounding 校验与本地降级）。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
from typing import Any
from urllib import request as urllib_request

import psycopg

from app.services.ai_contract_validator import (
    validate_ai_advice_contract,
    validate_ai_parse_contract,
)
from app.services.candidate_service import summarize_candidate_groups
from app.services.plan_service import get_plan_page_data

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/chat/completions"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"


def is_deepseek_configured() -> bool:
    return bool((os.environ.get("DEEPSEEK_API_KEY") or "").strip())


def _call_deepseek_json(
    system_prompt: str,
    user_prompt: str,
    *,
    api_key: str,
    base_url: str,
    model: str,
    expect_json: bool = False,
) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if expect_json:
        payload["response_format"] = {"type": "json_object"}

    req = urllib_request.Request(
        base_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib_request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["choices"][0]["message"]["content"].strip()


def build_plan_context_text(page_data: dict[str, Any]) -> str:
    """将 PostgreSQL 实测的成员学分缺口、锁课、候选班次与评课口碑整理为结构化上下文。"""
    plan = page_data["plan"]
    members = page_data["members"]
    candidates = page_data["candidates"]

    lines: list[str] = [
        f"共同选课（学期：{plan['semester']}，当前筛选：{page_data['selected_course']}）",
        "",
        "【计划成员、已锁课表与当前学分缺口】",
    ]
    for index, mem in enumerate(members, 1):
        locked_desc = (
            "；".join(f"{lk['section_id']} {lk['course_name']}({lk['meetings_display']})" for lk in mem["locked_sections"])
            if mem["locked_sections"]
            else "暂无已锁班次"
        )
        audit = mem.get("credit_audit")
        gap_txt = ""
        if audit:
            gaps = [
                f"{r['label']}(差{r['gap']})"
                for r in audit["rule_results"]
                if r["status"] == "in_progress" and r.get("gap")
            ]
            gap_txt = f" | 当前缺口：{'；'.join(gaps[:4])}" if gaps else " | 学分要求已基本满足"
        lines.append(f"- 成员 {index}：{locked_desc}{gap_txt}")

    lines.append("")
    lines.append("【候选班次白名单与评课社区口碑】")
    for cand in candidates:
        rev = cand.get("review")
        if rev:
            score_str = f"评课 {rev['icourse_score']}/10({rev['review_count']}评, {rev.get('workload_tag') or ''}/{rev.get('grading_tag') or ''})"
            crits = [c.get("criticism") for c in (rev.get("student_comments") or []) if c.get("criticism")]
            crit_str = f"；槽点：{' | '.join(crits[:2])}" if crits else ""
        else:
            score_str, crit_str = "暂无评课", ""
        lines.append(
            f"- section_id={cand['section_id']}《{cand['course_name']}》({cand['instructor_name']}·{cand['campus']}·{cand['meetings_display']}) "
            f"状态={cand['status']}({cand['status_reason']}) | {score_str}{crit_str}"
        )
        for m in cand["members"]:
            lines.append(
                f"    · {m['short_name']}：学分={m['credit_module_display']}，资格={m['eligibility_display']}，"
                f"硬冲突={len(m['conflicts'])}，偏好提醒={'、'.join(m['preference_warnings']) or '无'}"
            )

    return "\n".join(lines)


def _credit_fit(candidate: dict[str, Any]) -> str:
    return "；".join(f"{m['short_name']}：{m['credit_module_display']}" for m in candidate["members"])


def _group_item(candidate: dict[str, Any]) -> dict[str, Any]:
    """只暴露卡片所需信息。缺时段与缺资格可同时出现。"""
    return {
        "section_id": candidate["section_id"],
        "course_name": candidate["course_name"],
        "credits": candidate["credits"],
        "rating": (candidate.get("review") or {}).get("icourse_score"),
        "meetings_display": candidate["meetings_display"],
        "missing_schedule": not candidate["meetings"],
        "credit_fit_summary": _credit_fit(candidate),
        "reason": candidate["status_reason"],
    }


def _recommendation(rank: int, candidate: dict[str, Any]) -> dict[str, Any]:
    review = candidate.get("review") or {}
    highlights = []
    if review.get("grading_tag"):
        highlights.append(review["grading_tag"])
    warnings = [c["criticism"] for c in (review.get("student_comments") or []) if c.get("criticism")]
    for member in candidate["members"]:
        warnings.extend(member.get("preference_warnings") or [])
    return {
        "rank": rank,
        "section_id": candidate["section_id"],
        "course_name": candidate["course_name"],
        "verdict_status": "available",
        "why_recommended": candidate["status_reason"],
        "credit_fit_summary": _credit_fit(candidate),
        "review_highlights": highlights,
        "pitfall_warnings": warnings[:3],
    }


def ask_deepseek_advisor(
    conn: psycopg.Connection,
    plan_id: str,
    question: str,
    selected_course: str | None = None,
    api_key_override: str | None = None,
    *,
    search_query: str | None = None,
    department: str | None = None,
    education_level: str | None = None,
    limit: int = 30,
    section_ids: list[str] | None = None,
    local_only: bool = False,
) -> dict[str, Any]:
    """按服务端重算的可选范围推荐，页面参数只能进一步缩小范围。"""
    clean_q = (question or "").strip() or "结合两人的学分缺口、已锁课表和评课社区口碑，推荐最适合一起选的班次并提醒槽点。"
    page_data = get_plan_page_data(
        conn, plan_id=plan_id, selected_course=selected_course,
        search_query=search_query, department=department, education_level=education_level, limit=limit,
    )
    visible = set(section_ids) if section_ids is not None else None
    candidates = [c for c in page_data["candidates"] if visible is None or c["section_id"] in visible]
    for candidate in candidates:
        if candidate["meetings"] or candidate["status"] == "blocked":
            continue
        reason = "缺少上课时段，请向教务核对周次和节次"
        if candidate["status"] == "pending":
            reason = f"{candidate['status_reason']}；{reason}"
        candidate.update(status="pending", status_reason=reason)

    summary = summarize_candidate_groups(candidates, page_data["members"])
    grouped = summary["grouped"]
    available = grouped["available"]
    by_id = {c["section_id"]: c for c in available}
    allowed_ids = list(by_id)
    api_key = "" if local_only else (api_key_override or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    base_url = (os.environ.get("DEEPSEEK_BASE_URL") or DEFAULT_DEEPSEEK_BASE_URL).strip()
    model = (os.environ.get("DEEPSEEK_MODEL") or DEFAULT_DEEPSEEK_MODEL).strip()

    request_envelope = {
        "plan_id": plan_id,
        "semester": page_data["plan"]["semester"],
        "course_filter": page_data["selected_course"],
        "question": clean_q,
        "allowed_section_ids": allowed_ids,
        "provider": "deepseek" if api_key else "local_fallback",
        "model": model if api_key else "local-rule-preview",
    }

    def respond(ranked_ids: list[str], message: str, *, online=False, error=None) -> dict[str, Any]:
        # 推荐只是已确认组的优先子集，其余班次仍须完整展示。
        top = ranked_ids[:3]
        ordered = [by_id[sid] for sid in top] + [c for c in available if c["section_id"] not in top]
        groups = {
            status: [_group_item(c) for c in rows]
            for status, rows in dict(grouped, available=ordered).items()
        }
        contract = {
            "schema_version": "1.0",
            "request": request_envelope,
            "response": {
                "ok": True,
                "mode": "deepseek" if online else "local_fallback",
                "model": model if online else "local-rule-preview",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "grounding_checked": True,
                "groups": groups,
                "recommendations": [_recommendation(i, by_id[sid]) for i, sid in enumerate(top, 1)],
                "alternative_swaps": [],
                "markdown_summary": message,
                "error": error,
            },
        }
        validate_ai_advice_contract(contract)
        return contract

    def local(error: str | None = None) -> dict[str, Any]:
        prefer_credits = "缺口" in clean_q or "学分" in clean_q

        def rank(sid):
            candidate = by_id[sid]
            rating = (candidate.get("review") or {}).get("icourse_score") or 0.0
            gaps = sum(len(m["credit_impact"]["fills_rule_ids"]) for m in candidate["members"])
            return (gaps, rating) if prefer_credits else (rating, gaps)

        message = "优先考虑可补足更多学分要求的班次。" if prefer_credits else "优先考虑评课分数较高的班次。"
        if not candidates:
            message = "当前范围内没有班次，请调整筛选条件。"
        elif not available:
            message = summary["divergence_notice"] or "当前没有已确认可同修的班次。"
            if grouped["pending"]:
                message += "请先核对下方待核实项，再决定是否加入课表。"
        return respond(sorted(allowed_ids, key=rank, reverse=True), message, error=error)

    if not api_key or not allowed_ids:
        return local()

    # 云端仅选择优先顺序。资格、冲突、评课和学分信息均由服务端生成。
    context_text = build_plan_context_text(dict(page_data, candidates=available))
    system_prompt = (
        "你是中国科学技术大学选课顾问。按用户问题和给出的资料，"
        "从白名单中选出最匹配的至多三个班次，按优先级返回 JSON。"
        '格式为 {"recommendations":[{"section_id":"班次号"}]}，无需解释。'
    )
    user_prompt = f"数据库上下文：\n{context_text}\n允许选择的班次：{allowed_ids}\n用户问题：{clean_q}"
    try:
        raw = _call_deepseek_json(
            system_prompt, user_prompt, api_key=api_key, base_url=base_url, model=model, expect_json=True
        )
        items = json.loads(raw).get("recommendations")
        if not isinstance(items, list) or not items:
            return local("云端未给出有效班次，已使用本地分析。")
        ranked = []
        for item in items:
            sid = item.get("section_id")
            if not isinstance(sid, str) or sid not in by_id:
                return local("云端建议包含不可选班次，已使用本地分析。")
            if sid not in ranked:
                ranked.append(sid)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return local("云端暂不可用，已使用本地分析。")
    return respond(ranked, "已按你的问题为可选班次排序。", online=True)


def _cn_num_to_float(token: str) -> float | None:
    mapping = {"一": 1.0, "二": 2.0, "两": 2.0, "三": 3.0, "四": 4.0, "五": 5.0, "六": 6.0, "七": 7.0, "八": 8.0, "九": 9.0, "十": 10.0}
    if token in mapping:
        return mapping[token]
    try:
        return float(token)
    except ValueError:
        return None


def parse_rules_with_ai(
    raw_text: str,
    *,
    base_rule_template_id: str | None = None,
    api_key_override: str | None = None,
) -> dict[str, Any]:
    """Model 5A：将自然语言培养规则解析为待用户确认的 rule_overrides 草案（无 Key 时走中文正则兜底）。"""
    clean_text = (raw_text or "").strip()
    if not clean_text:
        raise ValueError("raw_text 不能为空")

    api_key = (api_key_override or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    base_url = (os.environ.get("DEEPSEEK_BASE_URL") or DEFAULT_DEEPSEEK_BASE_URL).strip()
    model = (os.environ.get("DEEPSEEK_MODEL") or DEFAULT_DEEPSEEK_MODEL).strip()

    request_obj = {
        "raw_text": clean_text,
        "base_rule_template_id": base_rule_template_id,
        "known_course_codes": [],
    }

    if api_key:
        system_prompt = (
            "你是中科大培养方案规则结构化解析器。把用户自然语言规则转为 JSON 对象，"
            "包含字段：proposed_rule_overrides (数组，常见 rule id 为 math-min-one, foundation-min, pro-combined-min, cross-major-transfer, quality-cap), "
            "proposed_custom_rules (数组), confidence (0~1 浮点数), ambiguities (字符串数组)。"
        )
        try:
            raw_json = _call_deepseek_json(
                system_prompt,
                f"基准模板：{base_rule_template_id or '无'}\n用户描述：{clean_text}",
                api_key=api_key,
                base_url=base_url,
                model=model,
                expect_json=True,
            )
            parsed = json.loads(raw_json)
            contract = {
                "schema_version": "1.0",
                "task_type": "parse_rules",
                "request": request_obj,
                "response": {
                    "mode": "deepseek",
                    "model": model,
                    "requires_user_confirmation": True,
                    "confidence": float(parsed.get("confidence", 0.85)),
                    "proposed_rule_overrides": list(parsed.get("proposed_rule_overrides") or []),
                    "proposed_custom_rules": list(parsed.get("proposed_custom_rules") or []),
                    "ambiguities": list(parsed.get("ambiguities") or []),
                },
            }
            validate_ai_parse_contract(contract)
            return contract
        except Exception:
            pass

    # 离线/无 Key 中文正则解析兜底（覆盖常见阈值、门数、跨专业上限、素质课上限表述）
    overrides: list[dict[str, Any]] = []
    ambiguities: list[str] = []

    m_math = re.search(r"数学课[^。；\n]*?([一二两三四五六七八九十\d]+)\s*门", clean_text)
    if m_math:
        val = _cn_num_to_float(m_math.group(1))
        if val is not None:
            overrides.append({"id": "math-min-one", "metric": "courses", "min": int(val), "label": f"数学类课程至少 {int(val)} 门"})

    m_found = re.search(r"(?:专业基础|必修课)[^。；\n]*?(?:大于等于|不低于|至少|>=|≥)\s*(\d+(?:\.\d+)?)\s*学分", clean_text)
    if m_found:
        val = float(m_found.group(1))
        overrides.append({"id": "foundation-min", "metric": "credits", "min": val, "label": f"专业基础/必修课 >= {val:g} 学分"})

    m_comb = re.search(r"(?:选修\s*\+\s*必修|必修\s*\+\s*选修|基础\s*\+\s*选修)[^。；\n]*?(?:大于等于|不低于|至少|>=|≥)\s*(\d+(?:\.\d+)?)\s*学分", clean_text)
    if m_comb:
        val = float(m_comb.group(1))
        overrides.append({"id": "pro-combined-min", "metric": "credits", "min": val, "label": f"选修 + 必修合计 >= {val:g} 学分"})

    m_cross = re.search(r"(?:其他专业|外专业|跨专业)[^。；\n]*?(?:最多|不超过|至多|<=|≤)\s*([一二两三四五六七八九十\d]+)\s*门", clean_text)
    if m_cross:
        val = _cn_num_to_float(m_cross.group(1))
        if val is not None:
            overrides.append(
                {
                    "id": "cross-major-transfer",
                    "metric": "courses",
                    "max": int(val),
                    "requires_approval": True,
                    "label": f"外专业课程认证本专业选修最多 {int(val)} 门",
                }
            )

    m_qual = re.search(r"素质[类课][^。；\n]*?(?:最多|不超过|至多|<=|≤)\s*(?:认证|认定)?\s*(\d+(?:\.\d+)?)\s*学分", clean_text)
    if m_qual:
        val = float(m_qual.group(1))
        overrides.append({"id": "quality-cap", "metric": "credits", "max": val, "label": f"素质类课程最多认证 {val:g} 学分"})

    if not overrides:
        ambiguities.append("未能用本地正则提取明确数字阈值，建议配置 DEEPSEEK_API_KEY 或手动填写规则表。")
    else:
        ambiguities.append("请核对各项阈值与规则 ID，确认无误后再保存生效。")

    contract = {
        "schema_version": "1.0",
        "task_type": "parse_rules",
        "request": request_obj,
        "response": {
            "mode": "regex_fallback",
            "model": "cn-regex-parser",
            "requires_user_confirmation": True,
            "confidence": 0.88 if overrides else 0.3,
            "proposed_rule_overrides": overrides,
            "proposed_custom_rules": [],
            "ambiguities": ambiguities,
        },
    }
    validate_ai_parse_contract(contract)
    return contract
