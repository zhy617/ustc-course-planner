"""纯内存时段、周次与自定义 busy_slots 冲突判定单元测试。"""

from __future__ import annotations

from app.services.conflict_service import (
    check_meeting_overlap,
    detect_member_conflicts,
    format_weeks,
)


def test_week_boundary_no_overlap_on_week_9():
    x02 = {"weekday": 2, "start_period": 1, "end_period": 2, "weeks": list(range(1, 9))}
    w9 = {"weekday": 2, "start_period": 1, "end_period": 2, "weeks": [9]}
    assert check_meeting_overlap(x02, w9) is None


def test_week_boundary_overlap_on_week_8():
    x02 = {"weekday": 2, "start_period": 1, "end_period": 2, "weeks": list(range(1, 9))}
    w8 = {"weekday": 2, "start_period": 1, "end_period": 2, "weeks": [8]}
    overlap = check_meeting_overlap(x02, w8)
    assert overlap is not None
    assert overlap["overlap_weeks"] == [8]


def test_odd_even_weeks_disjoint_and_inclusive_period():
    odd = {"weekday": 3, "start_period": 2, "end_period": 3, "weeks": [1, 3, 5]}
    even = {"weekday": 3, "start_period": 3, "end_period": 4, "weeks": [2, 4, 6]}
    assert check_meeting_overlap(odd, even) is None

    same_week = {"weekday": 3, "start_period": 3, "end_period": 4, "weeks": [3]}
    overlap = check_meeting_overlap(odd, same_week)
    assert overlap is not None
    assert overlap["start_period"] == 3 and overlap["end_period"] == 3


def test_detect_member_conflicts_handles_hard_and_soft_busy_slots():
    cand = {
        "section_id": "Y01",
        "meetings": [{"weekday": 3, "start_period": 6, "end_period": 7, "weeks": [1, 2, 3, 4]}],
    }
    busy_slots = [
        {"slot_id": 1, "label": "实验室组会", "weekday": 3, "start_period": 6, "end_period": 7, "weeks": [1, 2], "hard": True},
        {"slot_id": 2, "label": "想留出运动时间", "weekday": 3, "start_period": 7, "end_period": 8, "weeks": [3, 4], "hard": False},
    ]
    conflicts = detect_member_conflicts(cand, [], busy_slots)
    assert len(conflicts) == 2
    hard = [c for c in conflicts if c["hard"]]
    soft = [c for c in conflicts if not c["hard"]]
    assert len(hard) == 1 and "实验室组会" in hard[0]["summary"]
    assert len(soft) == 1 and "想留出运动时间" in soft[0]["summary"]


def test_format_weeks_compact():
    assert format_weeks([1, 2, 3, 4, 5, 7, 8]) == "第1-5,7-8周"
