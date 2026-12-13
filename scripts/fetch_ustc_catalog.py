"""抓取中国科大教务处（catalog.ustc.edu.cn）真实开课数据并转为 Model 2A CatalogSnapshot JSON。

用法示例：
  python scripts/fetch_ustc_catalog.py --semester-id 461 --semester-code 2026-Fall --import-db
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib import request as urllib_request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db import connect_db
from app.services.catalog_review_validator import validate_catalog_snapshot
from app.services.importers import import_catalog_snapshot

SEMESTER_LIST_URL = "https://catalog.ustc.edu.cn/api/teach/semester/list"
LESSON_LIST_URL_TMPL = "https://catalog.ustc.edu.cn/api/teach/lesson/list-for-teach/{semester_id}"

# 例：1~5,7~15周 2304 :2(3,4) 何志成  |  1~16(单)周 GT-B102 :1(1,2) 张三  |  6周 2304 :6(3,4)
MEETING_LINE_RE = re.compile(
    r"^\s*(?P<weeks>[^\s]+?)周\s+(?P<room>.*?)\s*:(?P<weekday>[1-7])\((?P<periods>[\d,]+)\)\s*(?P<teacher>.*)$"
)


def parse_weeks_spec(spec: str) -> list[int]:
    """将中科大周次描述（如 '1~5,7~15'、'1~16(单)'、'2~16(双)'、'6'）解析为升序去重整数数组。"""
    weeks: set[int] = set()
    cleaned = spec.replace("，", ",").replace("－", "~").replace("-", "~")
    for token in cleaned.split(","):
        token = token.strip()
        if not token:
            continue
        parity: str | None = None
        if "(单)" in token or "（单）" in token:
            parity = "odd"
            token = token.replace("(单)", "").replace("（单）", "").strip()
        elif "(双)" in token or "（双）" in token:
            parity = "even"
            token = token.replace("(双)", "").replace("（双）", "").strip()

        if "~" in token:
            parts = token.split("~", 1)
            try:
                s, e = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            for w in range(max(1, s), min(30, e) + 1):
                if parity == "odd" and w % 2 == 0:
                    continue
                if parity == "even" and w % 2 == 1:
                    continue
                weeks.add(w)
        else:
            try:
                w = int(token)
                if 1 <= w <= 30:
                    weeks.add(w)
            except ValueError:
                continue
    return sorted(weeks)


def parse_schedule_text(raw_text: str | None) -> tuple[list[dict[str, Any]], list[str]]:
    """解析 dateTimePlacePersonText.cn 为去重后的 Model 2A meetings 列表与教师列表。"""
    if not raw_text:
        return [], []

    meetings_by_key: dict[tuple[int, int, int, tuple[int, ...], str | None], dict[str, Any]] = {}
    teachers_seen: list[str] = []

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = MEETING_LINE_RE.match(line)
        if not m:
            continue

        weeks = parse_weeks_spec(m.group("weeks"))
        if not weeks:
            continue

        weekday = int(m.group("weekday"))
        period_nums = [int(p) for p in m.group("periods").split(",") if p.strip().isdigit()]
        period_nums = [p for p in period_nums if 1 <= p <= 13]
        if not period_nums:
            continue
        start_p, end_p = min(period_nums), max(period_nums)

        room = m.group("room").strip() or None
        teacher = m.group("teacher").strip() or None
        if teacher and teacher not in teachers_seen:
            teachers_seen.append(teacher)

        dedup_key = (weekday, start_p, end_p, tuple(weeks), room)
        if dedup_key not in meetings_by_key:
            meetings_by_key[dedup_key] = {
                "weekday": weekday,
                "start_period": start_p,
                "end_period": end_p,
                "weeks": weeks,
                "room": room,
                "instructor": teacher,
            }

    return list(meetings_by_key.values()), teachers_seen


def _normalize_edu_level(raw_lesson: dict[str, Any]) -> str | None:
    edu = raw_lesson.get("education") or {}
    edu_cn = str(edu.get("cn") or edu.get("nameZh") or "")
    if "本科" in edu_cn and "研" in edu_cn:
        return "both"
    if "研" in edu_cn or "硕" in edu_cn or "博" in edu_cn:
        return "grad"
    if "本科" in edu_cn:
        return "undergrad"
    if raw_lesson.get("graduateAndPostgraduate"):
        return "both"
    return None


def fetch_json(url: str) -> Any:
    req = urllib_request.Request(url, headers={"User-Agent": "Mozilla/5.0 (ustc-course-planner)"})
    with urllib_request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def build_catalog_snapshot(
    raw_lessons: list[dict[str, Any]],
    *,
    semester_id: int,
    semester_code: str,
    semester_name: str,
) -> tuple[dict[str, Any], int]:
    """将教务原始班次列表清洗为严格通过 Model 2A 校验的 CatalogSnapshot。"""
    sections: list[dict[str, Any]] = []
    seen_section_ids: set[str] = set()
    seen_sem_course_no: set[tuple[str, str]] = set()
    skipped = 0

    for item in raw_lessons:
        course = item.get("course") or {}
        course_code = str(course.get("code") or "").strip()
        course_name = str(course.get("cn") or course.get("nameZh") or "").strip()
        section_id = str(item.get("code") or "").strip()
        credits = item.get("credits")

        if not course_code or not course_name or not section_id:
            skipped += 1
            continue
        if not isinstance(credits, (int, float)) or credits <= 0:
            skipped += 1
            continue
        if section_id in seen_section_ids:
            skipped += 1
            continue

        # 从 section_id（如 022063.01）提取班号；冲突时回退到 lesson.id
        section_no = section_id.split(".", 1)[1] if "." in section_id else str(item.get("id") or "01")
        if (course_code, section_no) in seen_sem_course_no:
            section_no = f"{section_no}-{item.get('id')}"
        seen_sem_course_no.add((course_code, section_no))
        seen_section_ids.add(section_id)

        raw_sched_obj = item.get("dateTimePlacePersonText") or {}
        raw_sched_text = raw_sched_obj.get("cn") if isinstance(raw_sched_obj, dict) else str(raw_sched_obj or "")
        meetings, parsed_teachers = parse_schedule_text(raw_sched_text)

        # 合并 teacherAssignmentList 与排课文本解析出的教师名单
        api_teachers = [
            str(t.get("name") or t.get("cn") or "").strip()
            for t in (item.get("teacherAssignmentList") or [])
            if isinstance(t, dict) and (t.get("name") or t.get("cn"))
        ]
        instructors = api_teachers or parsed_teachers

        dept_obj = item.get("openDepartment") or {}
        campus_obj = item.get("campus") or {}
        cat_obj = item.get("courseCategory") or {}
        type_obj = item.get("courseType") or {}
        exam_obj = item.get("examMode") or {}
        lang_obj = item.get("teachLang") or {}

        admin_classes = [
            str(ac.get("cn") or ac.get("nameZh") or ac.get("code") or "").strip()
            for ac in (item.get("adminClasses") or [])
            if isinstance(ac, dict)
        ]
        admin_classes = [a for a in admin_classes if a]

        sections.append(
            {
                "ustc_lesson_id": item.get("id"),
                "section_id": section_id,
                "course_code": course_code,
                "course_name": course_name,
                "course_name_en": course.get("en") or None,
                "section_no": section_no,
                "credits": float(credits),
                "total_hours": float(item["period"]) if isinstance(item.get("period"), (int, float)) else None,
                "instructors": instructors,
                "department": dept_obj.get("cn") or None,
                "campus": campus_obj.get("cn") or None,
                "education_level": _normalize_edu_level(item),
                "course_category": cat_obj.get("cn") or None,
                "course_type": type_obj.get("cn") or None,
                "exam_mode": exam_obj.get("cn") or None,
                "teach_lang": lang_obj.get("cn") or None,
                "capacity": item.get("limitCount") if isinstance(item.get("limitCount"), int) and item["limitCount"] >= 0 else None,
                "enrolled_count": item.get("stdCount") if isinstance(item.get("stdCount"), int) and item["stdCount"] >= 0 else None,
                "target_admin_classes": admin_classes,
                "raw_schedule_text": raw_sched_text or None,
                "meetings": meetings,
            }
        )

    snapshot = {
        "schema_version": "1.0",
        "semester": {
            "ustc_semester_id": semester_id,
            "code": semester_code,
            "name": semester_name,
        },
        "source": {
            "source_id": f"ustc-catalog-{semester_code.lower()}",
            "title": f"中国科大教务处 {semester_name} 全量开课快照",
            "url": LESSON_LIST_URL_TMPL.format(semester_id=semester_id),
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "notes": f"自动抓取自 catalog.ustc.edu.cn，共清洗 {len(sections)} 个班次（跳过 {skipped} 条非学分/残缺记录）",
        },
        "sections": sections,
    }
    validate_catalog_snapshot(snapshot)
    return snapshot, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description="抓取中科大教务处开课数据并转为 Model 2A JSON / 写入 PostgreSQL")
    parser.add_argument("--semester-id", type=int, default=461, help="教务系统学期 ID（461=2026年秋季学期）")
    parser.add_argument("--semester-code", default="2026-Fall", help="本系统标准学期短码")
    parser.add_argument("--semester-name", default="2026年秋季学期", help="学期中文名称")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "data" / "catalog-2026-fall.json", help="输出 JSON 路径")
    parser.add_argument("--import-db", action="store_true", help="抓取并校验通过后直接导入本地 PostgreSQL")
    args = parser.parse_args()

    url = LESSON_LIST_URL_TMPL.format(semester_id=args.semester_id)
    print(f"正在从 {url} 拉取开课数据...")
    raw_lessons = fetch_json(url)
    print(f"拉取完成，原始记录 {len(raw_lessons)} 条，正在解析为 Model 2A CatalogSnapshot...")

    snapshot, skipped = build_catalog_snapshot(
        raw_lessons,
        semester_id=args.semester_id,
        semester_code=args.semester_code,
        semester_name=args.semester_name,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    total_meetings = sum(len(s["meetings"]) for s in snapshot["sections"])
    print(f"[OK] 已保存校验通过的 Model 2A 快照到 {args.out}")
    print(f"     有效班次={len(snapshot['sections'])}，解析时段={total_meetings}，跳过={skipped}")

    if args.import_db:
        conn = connect_db()
        try:
            stats = import_catalog_snapshot(conn, snapshot)
            print(f"[OK] 已导入 PostgreSQL: {stats}")
        finally:
            conn.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
