"""Model 2（教务开课快照 CatalogSnapshot 与评课社区快照 ReviewSnapshot）零依赖校验器。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_EXAMPLES_DIR = PROJECT_ROOT / "examples"

VALID_EDUCATION_LEVELS = {"undergrad", "grad", "both", None}


class CatalogReviewValidationError(ValueError):
    """Model 2 教务开课或评课社区快照校验失败。"""


def _validate_meeting_slot(slot: Any, ctx: str) -> None:
    if not isinstance(slot, dict):
        raise CatalogReviewValidationError(f"{ctx} 必须是对象")
    weekday = slot.get("weekday")
    start_p = slot.get("start_period")
    end_p = slot.get("end_period")
    weeks = slot.get("weeks")

    if not isinstance(weekday, int) or isinstance(weekday, bool) or not (1 <= weekday <= 7):
        raise CatalogReviewValidationError(f"{ctx}.weekday 必须为 1..7 的整数: {weekday!r}")
    if not isinstance(start_p, int) or isinstance(start_p, bool) or not (1 <= start_p <= 13):
        raise CatalogReviewValidationError(f"{ctx}.start_period 必须为 1..13 的整数: {start_p!r}")
    if not isinstance(end_p, int) or isinstance(end_p, bool) or not (start_p <= end_p <= 13):
        raise CatalogReviewValidationError(f"{ctx}.end_period 必须满足 {start_p} <= end_period <= 13: {end_p!r}")
    if (
        not isinstance(weeks, list)
        or not weeks
        or not all(isinstance(w, int) and not isinstance(w, bool) and 1 <= w <= 30 for w in weeks)
    ):
        raise CatalogReviewValidationError(f"{ctx}.weeks 必须为 1..30 的非空整数数组")
    if len(set(weeks)) != len(weeks):
        raise CatalogReviewValidationError(f"{ctx}.weeks 不能包含重复周次")


def validate_catalog_snapshot(data: dict[str, Any]) -> None:
    """校验 Model 2A: CatalogSnapshot。"""
    if not isinstance(data, dict) or data.get("schema_version") != "1.0":
        raise CatalogReviewValidationError("CatalogSnapshot 必须包含 schema_version == '1.0'")

    sem = data.get("semester")
    if not isinstance(sem, dict) or not sem.get("code") or not sem.get("name"):
        raise CatalogReviewValidationError("CatalogSnapshot.semester 必须包含非空 code 与 name")

    src = data.get("source")
    if not isinstance(src, dict) or not src.get("source_id") or not src.get("title") or not src.get("fetched_at"):
        raise CatalogReviewValidationError("CatalogSnapshot.source 必须包含 source_id、title 与 fetched_at")

    sections = data.get("sections")
    if not isinstance(sections, list):
        raise CatalogReviewValidationError("CatalogSnapshot.sections 必须为数组")

    seen_section_ids: set[str] = set()
    for idx, sec in enumerate(sections):
        ctx = f"sections[{idx}]"
        if not isinstance(sec, dict):
            raise CatalogReviewValidationError(f"{ctx} 必须是对象")
        for req in ("section_id", "course_code", "course_name", "section_no", "credits", "meetings"):
            if req not in sec:
                raise CatalogReviewValidationError(f"{ctx} 缺少必填字段: {req}")

        sid = sec["section_id"]
        if not isinstance(sid, str) or not sid:
            raise CatalogReviewValidationError(f"{ctx}.section_id 必须为非空字符串")
        if sid in seen_section_ids:
            raise CatalogReviewValidationError(f"发现重复 section_id: {sid!r}")
        seen_section_ids.add(sid)

        credits = sec["credits"]
        if not isinstance(credits, (int, float)) or isinstance(credits, bool) or credits <= 0:
            raise CatalogReviewValidationError(f"{ctx}.credits 必须为正数: {credits!r}")

        edu = sec.get("education_level")
        if edu not in VALID_EDUCATION_LEVELS:
            raise CatalogReviewValidationError(f"{ctx}.education_level 非法: {edu!r}")

        meetings = sec["meetings"]
        if not isinstance(meetings, list):
            raise CatalogReviewValidationError(f"{ctx}.meetings 必须为数组")
        for m_idx, m in enumerate(meetings):
            _validate_meeting_slot(m, f"{ctx}({sid}).meetings[{m_idx}]")


def validate_review_snapshot(data: dict[str, Any]) -> None:
    """校验 Model 2B: ReviewSnapshot。"""
    if not isinstance(data, dict) or data.get("schema_version") != "1.0":
        raise CatalogReviewValidationError("ReviewSnapshot 必须包含 schema_version == '1.0'")

    src = data.get("source")
    if not isinstance(src, dict) or not src.get("source_id") or not src.get("title") or not src.get("fetched_at"):
        raise CatalogReviewValidationError("ReviewSnapshot.source 必须包含 source_id、title 与 fetched_at")

    reviews = data.get("reviews")
    if not isinstance(reviews, list):
        raise CatalogReviewValidationError("ReviewSnapshot.reviews 必须为数组")

    seen_pairs: set[tuple[str, str]] = set()
    for idx, rev in enumerate(reviews):
        ctx = f"reviews[{idx}]"
        if not isinstance(rev, dict):
            raise CatalogReviewValidationError(f"{ctx} 必须是对象")
        code = rev.get("course_code")
        teacher = rev.get("instructor_name")
        count = rev.get("review_count")
        if not isinstance(code, str) or not code or not isinstance(teacher, str) or not teacher:
            raise CatalogReviewValidationError(f"{ctx} 必须包含非空 course_code 与 instructor_name")
        if (code, teacher) in seen_pairs:
            raise CatalogReviewValidationError(f"发现重复评课键 (course_code, instructor_name): {(code, teacher)!r}")
        seen_pairs.add((code, teacher))

        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise CatalogReviewValidationError(f"{ctx}.review_count 必须为非负整数")

        score = rev.get("icourse_score")
        if score is not None:
            if not isinstance(score, (int, float)) or isinstance(score, bool) or not (0 <= score <= 10):
                raise CatalogReviewValidationError(f"{ctx}.icourse_score 必须在 0..10 之间: {score!r}")

        comments = rev.get("student_comments", [])
        if not isinstance(comments, list):
            raise CatalogReviewValidationError(f"{ctx}.student_comments 必须为数组")
        for c_idx, cmt in enumerate(comments):
            if not isinstance(cmt, dict) or not cmt.get("content"):
                raise CatalogReviewValidationError(f"{ctx}.student_comments[{c_idx}] 必须包含非空 content")
            rating = cmt.get("rating")
            if rating is not None and (not isinstance(rating, (int, float)) or not (0 <= rating <= 10)):
                raise CatalogReviewValidationError(f"{ctx}.student_comments[{c_idx}].rating 必须在 0..10 之间")


def validate_catalog_and_review_examples(examples_dir: Path = DEFAULT_EXAMPLES_DIR) -> list[str]:
    """校验 examples/ 下所有 Model 2 样例文件。"""
    validated: list[str] = []
    if not examples_dir.is_dir():
        return validated
    for path in sorted(examples_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if path.name.startswith("catalog-"):
            validate_catalog_snapshot(data)
            validated.append(path.name)
        elif path.name.startswith("reviews-"):
            validate_review_snapshot(data)
            validated.append(path.name)
    return validated
