"""Model 5 DeepSeek AI 顾问与自然语言规则解析服务（带防幻觉 Grounding 校验与本地降级）。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request

import psycopg

from app.services.ai_contract_validator import (
    validate_ai_advice_contract,
    validate_ai_parse_contract,
)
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
        f"共享计划：{plan['title']}（学期：{plan['semester']}，当前筛选：{page_data['selected_course']}）",
        "",
        "【计划成员、已锁课表与当前学分缺口】",
    ]
    for mem in members:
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
        lines.append(f"- 成员 {mem['member_id']} {mem['nickname']}：{locked_desc}{gap_txt}")

    lines.append("")
    lines.append("【候选班次白名单与评课社区口碑】")
    for cand in candidates:
        rev = cand.get("review")
        if rev:
            score_str = f"评课 {rev['icourse_score']}/10({rev['review_count']}评, {rev.get('workload_tag') or ''}/{rev.get('grading_tag') or ''})"
            crits = [c.get("criticism") for c in rev.get("student_comments", []) if c.get("criticism")]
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

    if page_data.get("divergence_notice"):
        lines.append(f"\n【冲突诊断】{page_data['divergence_notice']}")
    return "\n".join(lines)


def _build_local_recommendations(page_data: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """无 DeepSeek Key 时基于 PostgreSQL 实测候选与评课分数生成确定性本地推荐。"""
    grouped = page_data["grouped_candidates"]
    avail = sorted(
        grouped["available"],
        key=lambda c: (c.get("review") or {}).get("icourse_score") or 0.0,
        reverse=True,
    )
    pending = grouped["pending"]
    blocked = grouped["blocked"]

    recs: list[dict[str, Any]] = []
    md_lines: list[str] = [
        "（当前未配置 `DEEPSEEK_API_KEY`，以下为符合 Model 5B Grounding 校验的本地规则分析预览。）",
        "",
    ]

    for idx, cand in enumerate(avail[:3], start=1):
        rev = cand.get("review")
        highlights: list[str] = []
        warnings: list[str] = []
        if rev:
            highlights.append(f"评课 {rev['icourse_score']}/10（{rev['review_count']}评）")
            if rev.get("grading_tag"):
                highlights.append(rev["grading_tag"])
            for cmt in rev.get("student_comments", [])[:2]:
                if cmt.get("criticism"):
                    warnings.append(cmt["criticism"])
        for m in cand["members"]:
            warnings.extend(m.get("preference_warnings") or [])

        credit_fit = "；".join(f"{m['short_name']}：{m['credit_module_display']}" for m in cand["members"])
        recs.append(
            {
                "rank": idx,
                "section_id": cand["section_id"],
                "course_name": cand["course_name"],
                "verdict_status": cand["status"],
                "why_recommended": cand["status_reason"],
                "credit_fit_summary": credit_fit,
                "review_highlights": highlights,
                "pitfall_warnings": warnings[:3],
            }
        )
        md_lines.append(
            f"{idx}. **推荐 `{cand['section_id']}` 《{cand['course_name']}》（{cand['instructor_name']} · {cand['campus']}）**\n"
            f"   - 学分口径：{credit_fit}\n"
            f"   - 口碑亮点：{' / '.join(highlights) if highlights else '暂无评课数据'}\n"
            f"   - 避坑提醒：{'；'.join(warnings[:2]) if warnings else '无明显槽点'}"
        )

    if not avail:
        md_lines.append("1. **当前无直接可同修班次**：" + (page_data.get("divergence_notice") or "请检查下方冲突并尝试调课。"))
    if pending:
        md_lines.append(f"- **待核实班次**：{'、'.join(c['section_id'] for c in pending)}（缺少报名资格依据）。")
    if blocked:
        md_lines.append(f"- **已排除班次**：{'；'.join(f'`{c['section_id']}`({c['status_reason']})' for c in blocked[:3])}。")

    return recs, "\n".join(md_lines)


def ask_deepseek_advisor(
    conn: psycopg.Connection,
    plan_id: str,
    question: str,
    selected_course: str | None = None,
    api_key_override: str | None = None,
) -> dict[str, Any]:
    """Model 5B：结合 PostgreSQL 实时数据给出受 Grounding 校验约束的选课建议。"""
    clean_q = (question or "").strip() or "结合两人的学分缺口、已锁课表和评课社区口碑，推荐最适合一起选的班次并提醒槽点。"
    page_data = get_plan_page_data(conn, plan_id=plan_id, selected_course=selected_course)
    allowed_ids = [c["section_id"] for c in page_data["candidates"]]
    allowed_set = set(allowed_ids)
    cand_by_id = {c["section_id"]: c for c in page_data["candidates"]}

    api_key = (api_key_override or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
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

    if not api_key:
        recs, md = _build_local_recommendations(page_data)
        contract = {
            "schema_version": "1.0",
            "request": request_envelope,
            "response": {
                "ok": True,
                "mode": "local_fallback",
                "model": "local-rule-preview",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "grounding_checked": True,
                "recommendations": recs,
                "alternative_swaps": [],
                "markdown_summary": md,
                "error": None,
            },
        }
        validate_ai_advice_contract(contract)
        return contract

    context_text = build_plan_context_text(page_data)
    system_prompt = (
        "你是中国科学技术大学（USTC）跨专业选课顾问。严格依据数据库上下文返回 JSON 对象，"
        "格式必须包含字段：recommendations (数组，每项含 rank, section_id, why_recommended, credit_fit_summary, review_highlights, pitfall_warnings) "
        "与 markdown_summary (简洁中文分点建议)。"
        "硬性约束：recommendations 中的 section_id 必须严格来自上下文白名单，绝对禁止编造任何班次号。"
    )
    user_prompt = f"数据库实时上下文：\n{context_text}\n\n允许引用的 section_id 白名单：{allowed_ids}\n\n用户问题：{clean_q}"

    try:
        raw_content = _call_deepseek_json(
            system_prompt,
            user_prompt,
            api_key=api_key,
            base_url=base_url,
            model=model,
            expect_json=True,
        )
        parsed = json.loads(raw_content)
        raw_recs = parsed.get("recommendations") or []
        # 严格执行防幻觉 Grounding 过滤，仅保留白名单内的真实 section_id
        grounded_recs: list[dict[str, Any]] = []
        for item in raw_recs:
            sid = str(item.get("section_id") or "")
            if sid not in allowed_set:
                continue
            src_cand = cand_by_id[sid]
            grounded_recs.append(
                {
                    "rank": len(grounded_recs) + 1,
                    "section_id": sid,
                    "course_name": src_cand["course_name"],
                    "verdict_status": src_cand["status"],
                    "why_recommended": str(item.get("why_recommended") or src_cand["status_reason"]),
                    "credit_fit_summary": item.get("credit_fit_summary"),
                    "review_highlights": list(item.get("review_highlights") or []),
                    "pitfall_warnings": list(item.get("pitfall_warnings") or []),
                }
            )

        md_summary = str(parsed.get("markdown_summary") or "已完成分析，请查看推荐列表。")
        contract = {
            "schema_version": "1.0",
            "request": request_envelope,
            "response": {
                "ok": True,
                "mode": "deepseek",
                "model": model,
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "grounding_checked": True,
                "recommendations": grounded_recs,
                "alternative_swaps": [],
                "markdown_summary": md_summary,
                "error": None,
            },
        }
        validate_ai_advice_contract(contract)
        return contract
    except urllib_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:300]
        return {
            "schema_version": "1.0",
            "request": request_envelope,
            "response": {
                "ok": False,
                "mode": "error",
                "model": model,
                "grounding_checked": False,
                "recommendations": [],
                "alternative_swaps": [],
                "markdown_summary": f"DeepSeek API 调用失败（HTTP {exc.code}）",
                "error": f"DeepSeek API HTTP {exc.code}: {detail}",
            },
        }
    except Exception as exc:
        return {
            "schema_version": "1.0",
            "request": request_envelope,
            "response": {
                "ok": False,
                "mode": "error",
                "model": model,
                "grounding_checked": False,
                "recommendations": [],
                "alternative_swaps": [],
                "markdown_summary": f"DeepSeek 调用异常：{exc}",
                "error": str(exc),
            },
        }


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
