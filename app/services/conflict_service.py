"""纯内存时间与周次冲突判定服务（零数据库依赖，支持已锁班次与强/软 busy_slots 占位）。"""

from __future__ import annotations

from typing import Any

WEEKDAY_LABELS: dict[int, str] = {
    1: "周一",
    2: "周二",
    3: "周三",
    4: "周四",
    5: "周五",
    6: "周六",
    7: "周日",
}


def _extract_week_set(meeting: dict[str, Any]) -> set[int]:
    weeks = meeting.get("weeks")
    if weeks:
        return {int(w) for w in weeks}
    week_start = meeting.get("week_start")
    week_end = meeting.get("week_end")
    if week_start is not None and week_end is not None:
        return set(range(int(week_start), int(week_end) + 1))
    return set()


def format_weeks(weeks: list[int] | set[int]) -> str:
    """将周集合格式化为紧凑中文区间，例如 [1..8] -> '第1-8周'，[1,3,5] -> '第1,3,5周'。"""
    sorted_weeks = sorted({int(w) for w in weeks})
    if not sorted_weeks:
        return "周次未定"

    ranges: list[str] = []
    run_start = sorted_weeks[0]
    run_end = sorted_weeks[0]
    for w in sorted_weeks[1:]:
        if w == run_end + 1:
            run_end = w
        else:
            ranges.append(f"{run_start}-{run_end}" if run_start != run_end else f"{run_start}")
            run_start = run_end = w
    ranges.append(f"{run_start}-{run_end}" if run_start != run_end else f"{run_start}")
    return f"第{','.join(ranges)}周"


def format_period_span(start_period: int, end_period: int) -> str:
    if start_period == end_period:
        return f"第{start_period}节"
    return f"第{start_period}-{end_period}节"


def format_meeting(meeting: dict[str, Any]) -> str:
    day_label = WEEKDAY_LABELS.get(int(meeting["weekday"]), f"周{meeting['weekday']}")
    period_label = format_period_span(int(meeting["start_period"]), int(meeting["end_period"]))
    weeks_label = format_weeks(_extract_week_set(meeting))
    loc_val = meeting.get("room") or meeting.get("location")
    loc = f" @{loc_val}" if loc_val else ""
    return f"{day_label} {period_label}（{weeks_label}）{loc}"


def format_meetings_summary(meetings: list[dict[str, Any]]) -> str:
    if not meetings:
        return "时间待定"
    return "；".join(format_meeting(m) for m in meetings)


def check_meeting_overlap(
    candidate_meeting: dict[str, Any],
    other_meeting: dict[str, Any],
) -> dict[str, Any] | None:
    """判断两段上课时间是否存在星期、节次区间与实际周集合的三重交集（均含端点）。"""
    cand_day = int(candidate_meeting["weekday"])
    other_day = int(other_meeting["weekday"])
    if cand_day != other_day:
        return None

    overlap_start = max(int(candidate_meeting["start_period"]), int(other_meeting["start_period"]))
    overlap_end = min(int(candidate_meeting["end_period"]), int(other_meeting["end_period"]))
    if overlap_start > overlap_end:
        return None

    overlap_weeks = sorted(_extract_week_set(candidate_meeting) & _extract_week_set(other_meeting))
    if not overlap_weeks:
        return None

    weekday_label = WEEKDAY_LABELS.get(cand_day, f"周{cand_day}")
    period_label = format_period_span(overlap_start, overlap_end)
    weeks_label = format_weeks(overlap_weeks)

    return {
        "weekday": cand_day,
        "weekday_label": weekday_label,
        "start_period": overlap_start,
        "end_period": overlap_end,
        "period_display": period_label,
        "overlap_weeks": overlap_weeks,
        "overlap_weeks_display": weeks_label,
    }


def detect_member_conflicts(
    candidate_section: dict[str, Any],
    member_locked_sections: list[dict[str, Any]],
    member_busy_slots: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """检查候选班次与单个成员已锁班次及自定义 busy_slots（含 hard=True/False）的全部时段重叠。"""
    conflicts: list[dict[str, Any]] = []
    cand_id = candidate_section["section_id"]
    cand_meetings = candidate_section.get("meetings") or []

    # 1. 与已锁定班次的硬冲突
    for locked_sec in member_locked_sections:
        if locked_sec["section_id"] == cand_id:
            continue
        for c_m in cand_meetings:
            for l_m in locked_sec.get("meetings") or []:
                overlap = check_meeting_overlap(c_m, l_m)
                if overlap is not None:
                    course_title = locked_sec.get("course_name") or locked_sec.get("course_code") or ""
                    course_suffix = f"（{course_title}）" if course_title else ""
                    summary = (
                        f"与已锁 {locked_sec['section_id']}{course_suffix} 冲突："
                        f"{overlap['weekday_label']} {overlap['period_display']}，"
                        f"重合{overlap['overlap_weeks_display']}"
                    )
                    conflicts.append(
                        {
                            "source_type": "locked_section",
                            "hard": True,
                            "ref_id": locked_sec["section_id"],
                            "ref_label": course_title or locked_sec["section_id"],
                            "locked_section_id": locked_sec["section_id"],
                            "weekday": overlap["weekday"],
                            "start_period": overlap["start_period"],
                            "end_period": overlap["end_period"],
                            "overlap_weeks": overlap["overlap_weeks"],
                            "summary": summary,
                        }
                    )

    # 2. 与个人自定义占位（busy_slots）的强/软冲突
    for idx, slot in enumerate(member_busy_slots or []):
        is_hard = bool(slot.get("hard", True))
        slot_label = slot.get("label") or f"自定占位#{idx + 1}"
        slot_ref = f"busy:{slot.get('slot_id', idx)}"
        for c_m in cand_meetings:
            overlap = check_meeting_overlap(c_m, slot)
            if overlap is not None:
                kind_txt = "强冲突占位" if is_hard else "软偏好占位"
                summary = (
                    f"与{kind_txt}「{slot_label}」冲突："
                    f"{overlap['weekday_label']} {overlap['period_display']}，"
                    f"重合{overlap['overlap_weeks_display']}"
                )
                conflicts.append(
                    {
                        "source_type": "busy_slot",
                        "hard": is_hard,
                        "ref_id": slot_ref,
                        "ref_label": slot_label,
                        "weekday": overlap["weekday"],
                        "start_period": overlap["start_period"],
                        "end_period": overlap["end_period"],
                        "overlap_weeks": overlap["overlap_weeks"],
                        "summary": summary,
                    }
                )

    return conflicts
