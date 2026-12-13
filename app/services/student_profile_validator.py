"""Model 3（便携式学生个人档案 StudentProfile）零依赖结构与跨模型规则引用校验器。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.services.rule_loader import DEFAULT_RULES_DIR, VALID_DEGREE_LEVELS, discover_profiles

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_EXAMPLES_DIR = PROJECT_ROOT / "examples"

VALID_COURSE_STATUSES = {"completed", "in_progress", "waived"}
VALID_APPROVAL_STATUSES = {"not_required", "pending_advisor", "approved"}


class StudentProfileValidationError(ValueError):
    """Model 3 学生个人档案字段或跨模型引用校验失败。"""


def _validate_busy_slot(slot: Any, ctx: str) -> None:
    if not isinstance(slot, dict) or not slot.get("label"):
        raise StudentProfileValidationError(f"{ctx} 必须是包含非空 label 的对象")

    weekday = slot.get("weekday")
    start_p = slot.get("start_period")
    end_p = slot.get("end_period")
    weeks = slot.get("weeks")

    if not isinstance(weekday, int) or isinstance(weekday, bool) or not (1 <= weekday <= 7):
        raise StudentProfileValidationError(f"{ctx}.weekday 必须为 1..7 的整数: {weekday!r}")
    if not isinstance(start_p, int) or isinstance(start_p, bool) or not (1 <= start_p <= 13):
        raise StudentProfileValidationError(f"{ctx}.start_period 必须为 1..13 的整数: {start_p!r}")
    if not isinstance(end_p, int) or isinstance(end_p, bool) or not (start_p <= end_p <= 13):
        raise StudentProfileValidationError(f"{ctx}.end_period 必须满足 {start_p} <= end_period <= 13: {end_p!r}")
    if (
        not isinstance(weeks, list)
        or not weeks
        or not all(isinstance(w, int) and not isinstance(w, bool) and 1 <= w <= 30 for w in weeks)
    ):
        raise StudentProfileValidationError(f"{ctx}.weeks 必须为 1..30 的非空整数数组")
    if len(set(weeks)) != len(weeks):
        raise StudentProfileValidationError(f"{ctx}.weeks 不能包含重复周次")


def validate_student_profile(
    data: dict[str, Any],
    *,
    rules_dir: Path | None = DEFAULT_RULES_DIR,
) -> None:
    """校验 Model 3: StudentProfile，并可选交叉校验 rule_template_id 是否存在于 Model 1 规则库。"""
    if not isinstance(data, dict) or data.get("schema_version") != "1.0":
        raise StudentProfileValidationError("StudentProfile 必须包含 schema_version == '1.0'")

    prof = data.get("profile")
    if not isinstance(prof, dict) or not prof.get("nickname"):
        raise StudentProfileValidationError("StudentProfile.profile 必须包含非空 nickname")
    if prof.get("degree_level") not in VALID_DEGREE_LEVELS:
        raise StudentProfileValidationError(f"非法的 profile.degree_level: {prof.get('degree_level')!r}")

    acad = data.get("academic_rules")
    if not isinstance(acad, dict) or "rule_template_id" not in acad:
        raise StudentProfileValidationError("StudentProfile.academic_rules 必须包含 rule_template_id 键")

    tpl_id = acad["rule_template_id"]
    if tpl_id is not None:
        if not isinstance(tpl_id, str) or not tpl_id:
            raise StudentProfileValidationError("academic_rules.rule_template_id 必须为非空字符串或 null")
        if rules_dir is not None:
            known_profiles = discover_profiles(rules_dir)
            if tpl_id not in known_profiles:
                raise StudentProfileValidationError(f"academic_rules.rule_template_id 在 rules/ 中不存在: {tpl_id!r}")
            if known_profiles[tpl_id]["meta"]["is_abstract"]:
                raise StudentProfileValidationError(f"不能直接绑定抽象基线模板作为个人规则: {tpl_id!r}")

    for code, ov in (acad.get("course_overrides") or {}).items():
        if not isinstance(ov, dict):
            raise StudentProfileValidationError(f"course_overrides[{code!r}] 必须是对象")
        appr = ov.get("approval_status")
        if appr is not None and appr not in VALID_APPROVAL_STATUSES:
            raise StudentProfileValidationError(f"course_overrides[{code!r}].approval_status 非法: {appr!r}")

    for idx, item in enumerate(data.get("completed_courses", [])):
        ctx = f"completed_courses[{idx}]"
        if not isinstance(item, dict) or not item.get("code"):
            raise StudentProfileValidationError(f"{ctx} 必须包含非空 code")
        credits = item.get("credits")
        if not isinstance(credits, (int, float)) or isinstance(credits, bool) or credits < 0:
            raise StudentProfileValidationError(f"{ctx}.credits 必须为非负数")
        score = item.get("score")
        if score is not None and (not isinstance(score, (int, float)) or not (0 <= score <= 100)):
            raise StudentProfileValidationError(f"{ctx}.score 必须在 0..100 之间")
        st = item.get("status", "completed")
        if st not in VALID_COURSE_STATUSES:
            raise StudentProfileValidationError(f"{ctx}.status 非法: {st!r}")

    sched = data.get("schedule")
    if not isinstance(sched, dict) or not sched.get("semester") or not isinstance(sched.get("locked_section_ids"), list):
        raise StudentProfileValidationError("StudentProfile.schedule 必须包含 semester 与 locked_section_ids 数组")
    locked_ids = sched["locked_section_ids"]
    if len(set(locked_ids)) != len(locked_ids):
        raise StudentProfileValidationError("schedule.locked_section_ids 不能包含重复班次 ID")

    for idx, slot in enumerate(sched.get("busy_slots", [])):
        _validate_busy_slot(slot, f"schedule.busy_slots[{idx}]")


def validate_student_profile_examples(
    examples_dir: Path = DEFAULT_EXAMPLES_DIR,
    rules_dir: Path = DEFAULT_RULES_DIR,
) -> list[str]:
    """校验 examples/ 下所有 Model 3 学生档案样例。"""
    validated: list[str] = []
    if not examples_dir.is_dir():
        return validated
    for path in sorted(examples_dir.glob("student-profile-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        validate_student_profile(data, rules_dir=rules_dir)
        validated.append(path.name)
    return validated
