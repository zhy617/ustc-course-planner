"""Model 5（AI 自然语言解析契约 AIParseContract 与防幻觉选课顾问契约 AIAdviceContract）校验器。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_EXAMPLES_DIR = PROJECT_ROOT / "examples"

VALID_PARSE_TASKS = {"parse_rules", "parse_completed_courses"}
VALID_PARSE_MODES = {"deepseek", "openai_compatible", "regex_fallback"}
VALID_ADVICE_MODES = {"deepseek", "openai_compatible", "local_fallback", "error"}
ADVISOR_GROUPS = {"available", "pending", "blocked"}


class AIContractValidationError(ValueError):
    """Model 5 AI 契约结构、安全确认约束或防幻觉 Grounding 校验失败。"""


def validate_ai_parse_contract(data: dict[str, Any]) -> None:
    """校验 Model 5A: AIParseContract，强制要求 requires_user_confirmation === True。"""
    if not isinstance(data, dict) or data.get("schema_version") != "1.0":
        raise AIContractValidationError("AIParseContract 必须包含 schema_version == '1.0'")

    task_type = data.get("task_type")
    if task_type not in VALID_PARSE_TASKS:
        raise AIContractValidationError(f"不支持的 task_type: {task_type!r}")

    req = data.get("request")
    resp = data.get("response")
    if not isinstance(req, dict) or not req.get("raw_text"):
        raise AIContractValidationError("AIParseContract.request 必须包含非空 raw_text")
    if not isinstance(resp, dict):
        raise AIContractValidationError("AIParseContract.response 必须为对象")

    if resp.get("mode") not in VALID_PARSE_MODES:
        raise AIContractValidationError(f"非法的 response.mode: {resp.get('mode')!r}")
    if resp.get("requires_user_confirmation") is not True:
        raise AIContractValidationError("安全约束违反：response.requires_user_confirmation 必须恒为 true")

    conf = resp.get("confidence")
    if not isinstance(conf, (int, float)) or isinstance(conf, bool) or not (0 <= conf <= 1):
        raise AIContractValidationError(f"response.confidence 必须在 0..1 之间: {conf!r}")

    if not isinstance(resp.get("ambiguities"), list):
        raise AIContractValidationError("response.ambiguities 必须为数组")

    if task_type == "parse_rules":
        has_overrides = isinstance(resp.get("proposed_rule_overrides"), list)
        has_custom = isinstance(resp.get("proposed_custom_rules"), list)
        if not (has_overrides or has_custom):
            raise AIContractValidationError("parse_rules 响应必须包含 proposed_rule_overrides 或 proposed_custom_rules")
    elif task_type == "parse_completed_courses":
        courses = resp.get("proposed_completed_courses")
        if not isinstance(courses, list):
            raise AIContractValidationError("parse_completed_courses 响应必须包含 proposed_completed_courses 数组")


def validate_ai_advice_contract(data: dict[str, Any]) -> None:
    """校验 Model 5B: AIAdviceContract，强制执行防幻觉 Grounding 白名单检查。"""
    if not isinstance(data, dict) or data.get("schema_version") != "1.0":
        raise AIContractValidationError("AIAdviceContract 必须包含 schema_version == '1.0'")

    req = data.get("request")
    resp = data.get("response")
    if not isinstance(req, dict) or not req.get("plan_id") or not req.get("question"):
        raise AIContractValidationError("AIAdviceContract.request 必须包含 plan_id 与 question")
    allowed_ids = req.get("allowed_section_ids")
    if not isinstance(allowed_ids, list) or not all(isinstance(x, str) and x for x in allowed_ids):
        raise AIContractValidationError("request.allowed_section_ids 必须为非空字符串数组")
    allowed_set = set(allowed_ids)

    if not isinstance(resp, dict):
        raise AIContractValidationError("AIAdviceContract.response 必须为对象")
    if resp.get("mode") not in VALID_ADVICE_MODES:
        raise AIContractValidationError(f"非法的 response.mode: {resp.get('mode')!r}")
    if not isinstance(resp.get("ok"), bool) or not isinstance(resp.get("grounding_checked"), bool):
        raise AIContractValidationError("response.ok 与 response.grounding_checked 必须为布尔值")
    if not resp.get("markdown_summary"):
        raise AIContractValidationError("response.markdown_summary 不能为空")

    if "groups" in resp:  # 兼容未携带分组的 v1.0 历史响应
        groups = resp["groups"]
        if not isinstance(groups, dict) or set(groups) != ADVISOR_GROUPS:
            raise AIContractValidationError("groups 必须包含 available、pending、blocked")
        seen = set()
        for status, rows in groups.items():
            if not isinstance(rows, list):
                raise AIContractValidationError(f"groups.{status} 必须为数组")
            for row in rows:
                sid = row.get("section_id") if isinstance(row, dict) else None
                if not isinstance(sid, str) or not sid or sid in seen or not row.get("reason"):
                    raise AIContractValidationError("分组班次须有唯一编号和判定理由")
                if (sid in allowed_set) != (status == "available"):
                    raise AIContractValidationError("分组与可选班次白名单不一致")
                if status == "available" and row.get("missing_schedule") is not False:
                    raise AIContractValidationError("时段未知的班次不可推荐")
                seen.add(sid)
        if not allowed_set.issubset(seen):
            raise AIContractValidationError("白名单班次未完整分组")

    recs = resp.get("recommendations")
    if not isinstance(recs, list):
        raise AIContractValidationError("response.recommendations 必须为数组")

    expected_rank = 1
    for idx, rec in enumerate(recs):
        ctx = f"response.recommendations[{idx}]"
        if not isinstance(rec, dict):
            raise AIContractValidationError(f"{ctx} 必须是对象")
        if rec.get("rank") != expected_rank:
            raise AIContractValidationError(f"{ctx}.rank 应为 {expected_rank}，实际为 {rec.get('rank')!r}")
        expected_rank += 1

        sid = rec.get("section_id")
        if sid not in allowed_set:
            raise AIContractValidationError(
                f"防幻觉 Grounding 失败：{ctx}.section_id ({sid!r}) 不在 allowed_section_ids 白名单中"
            )
        if rec.get("verdict_status") != "available":
            raise AIContractValidationError(f"{ctx}.verdict_status 非法: {rec.get('verdict_status')!r}")
        if not rec.get("why_recommended"):
            raise AIContractValidationError(f"{ctx}.why_recommended 不能为空")

    for s_idx, swap in enumerate(resp.get("alternative_swaps", [])):
        if swap.get("unlocks_section_id") not in allowed_set:
            raise AIContractValidationError(
                f"防幻觉 Grounding 失败：alternative_swaps[{s_idx}].unlocks_section_id 不在白名单中"
            )


def validate_ai_contract_examples(examples_dir: Path = DEFAULT_EXAMPLES_DIR) -> list[str]:
    """校验 examples/ 下所有 Model 5 AI 契约样例。"""
    validated: list[str] = []
    if not examples_dir.is_dir():
        return validated
    for path in sorted(examples_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if path.name.startswith("ai-parse-"):
            validate_ai_parse_contract(data)
            validated.append(path.name)
        elif path.name.startswith("ai-advice-"):
            validate_ai_advice_contract(data)
            validated.append(path.name)
    return validated
