"""统计 2026 秋中科大真实开课快照与评课快照的数据质量、分布与覆盖率（供报告 2.1 使用）。

用法示例：
  # 1. 分析本地教务快照与评课快照，并生成 Markdown 报告
  python scripts/check_data_quality.py \
      --catalog data/catalog-2026-fall.json \
      --reviews data/reviews-2026-fall.json \
      --markdown-out docs/data-quality-report.md

  # 2. 仅分析教务快照并在终端打印报告
  python scripts/check_data_quality.py --catalog data/catalog-2026-fall.json

  # 3. 直接统计本地 PostgreSQL 中的已入库数据
  python scripts/check_data_quality.py --from-db --semester 2026-Fall
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db import connect_db
from app.repositories import catalog_repo

COMPLETENESS_FIELDS: tuple[tuple[str, str], ...] = (
    ("course_code", "课程号 (course_code)"),
    ("course_name", "中文课名 (course_name)"),
    ("course_name_en", "英文课名 (course_name_en)"),
    ("department", "开课单位 (department)"),
    ("campus", "开课校区 (campus)"),
    ("education_level", "培养层次 (education_level)"),
    ("course_category", "课程类别 (course_category)"),
    ("course_type", "教学类型 (course_type)"),
    ("exam_mode", "考核方式 (exam_mode)"),
    ("teach_lang", "授课语言 (teach_lang)"),
    ("instructors", "任课教师 (instructors)"),
    ("capacity", "容量上限 (capacity)"),
    ("enrolled_count", "已选人数 (enrolled_count)"),
    ("raw_schedule_text", "原始排课文本 (raw_schedule_text)"),
    ("meetings", "结构化排课时段 (meetings)"),
)

EDU_LABELS = {
    "undergrad": "本科 (undergrad)",
    "grad": "研究生 (grad)",
    "both": "本研贯通 (both)",
    None: "未标注 (null)",
}


def _pct(part: int, total: int) -> float:
    return round((part / total) * 100.0, 2) if total > 0 else 0.0


def _is_non_empty(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, (list, tuple, set, dict)):
        return len(val) > 0
    return True


def _is_contiguous_weeks(weeks: list[int]) -> bool:
    if len(weeks) <= 1:
        return True
    s = sorted(weeks)
    return s == list(range(s[0], s[-1] + 1))


def load_from_db(semester: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """从本地 PostgreSQL 读取指定学期的班次与评课快照结构。"""
    conn = connect_db()
    try:
        sections = catalog_repo.list_sections_with_meetings(conn, semester)
        reviews_map = catalog_repo.list_course_reviews(conn)
    finally:
        conn.close()

    catalog_data = {
        "semester": {"code": semester, "name": semester},
        "source": {
            "source_id": f"postgresql:{semester}",
            "title": f"PostgreSQL 本地库 {semester} 开课数据",
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "sections": sections,
    }
    review_data = {
        "source": {
            "source_id": "postgresql:course_reviews",
            "title": "PostgreSQL 本地库 course_reviews",
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "reviews": list(reviews_map.values()),
    }
    return catalog_data, review_data


def analyze_catalog_and_reviews(
    catalog_data: dict[str, Any],
    review_data: dict[str, Any] | None = None,
    *,
    top_depts: int = 15,
) -> dict[str, Any]:
    """计算开课快照与评课快照的全维度数据质量指标。"""
    sections = list(catalog_data.get("sections") or [])
    total_sections = len(sections)

    unique_courses = {s.get("course_code") for s in sections if s.get("course_code")}
    unique_teachers = {
        str(t).strip()
        for s in sections
        for t in (s.get("instructors") or [])
        if t and str(t).strip()
    }
    unique_depts = {s.get("department") for s in sections if s.get("department")}
    unique_campuses = {s.get("campus") for s in sections if s.get("campus")}

    # 1. 字段完整性
    completeness: list[dict[str, Any]] = []
    for field_key, label in COMPLETENESS_FIELDS:
        filled = sum(1 for s in sections if _is_non_empty(s.get(field_key)))
        completeness.append(
            {
                "field": field_key,
                "label": label,
                "filled": filled,
                "missing": total_sections - filled,
                "rate_pct": _pct(filled, total_sections),
            }
        )

    # 2. 排课时段与周次特征
    total_meetings = 0
    sections_with_meetings = 0
    sections_missing_no_raw = 0
    sections_missing_unparsed_raw = 0
    non_contiguous_meetings = 0
    meetings_missing_room = 0
    weekday_counter: Counter[int] = Counter()

    for s in sections:
        meetings = s.get("meetings") or []
        raw_text = (s.get("raw_schedule_text") or "").strip()
        if meetings:
            sections_with_meetings += 1
            total_meetings += len(meetings)
            for m in meetings:
                wd = m.get("weekday")
                if isinstance(wd, int):
                    weekday_counter[wd] += 1
                weeks = [int(w) for w in (m.get("weeks") or [])]
                if weeks and not _is_contiguous_weeks(weeks):
                    non_contiguous_meetings += 1
                if not _is_non_empty(m.get("room") or m.get("location")):
                    meetings_missing_room += 1
        else:
            if raw_text:
                sections_missing_unparsed_raw += 1
            else:
                sections_missing_no_raw += 1

    missing_meetings_total = total_sections - sections_with_meetings

    # 3. 层次、开课单位与校区分布
    edu_counter = Counter(s.get("education_level") for s in sections)
    edu_distribution = [
        {
            "level": key,
            "label": EDU_LABELS.get(key, str(key)),
            "sections": count,
            "rate_pct": _pct(count, total_sections),
        }
        for key, count in edu_counter.most_common()
    ]

    dept_counter = Counter(s.get("department") or "未标注" for s in sections)
    dept_distribution = [
        {
            "department": dept,
            "sections": count,
            "rate_pct": _pct(count, total_sections),
        }
        for dept, count in dept_counter.most_common(top_depts)
    ]

    campus_counter = Counter(s.get("campus") or "未标注" for s in sections)
    campus_distribution = [
        {
            "campus": campus,
            "sections": count,
            "rate_pct": _pct(count, total_sections),
        }
        for campus, count in campus_counter.most_common()
    ]

    # 4. 评课覆盖率与评分分布
    review_stats: dict[str, Any] | None = None
    if review_data is not None:
        reviews = list(review_data.get("reviews") or [])
        review_pairs = {
            (str(r["course_code"]), str(r["instructor_name"]))
            for r in reviews
            if r.get("course_code") and r.get("instructor_name")
        }
        review_courses = {code for code, _ in review_pairs}

        matched_courses = unique_courses & review_courses
        matched_sections_exact = 0
        matched_sections_course_only = 0
        sections_in_reviewed_courses = 0
        matched_sections_within_reviewed = 0

        for s in sections:
            code = s.get("course_code")
            teachers = [str(t).strip() for t in (s.get("instructors") or []) if t and str(t).strip()]
            in_reviewed_course = code in review_courses
            if in_reviewed_course:
                sections_in_reviewed_courses += 1
                matched_sections_course_only += 1
            if any((code, t) in review_pairs for t in teachers):
                matched_sections_exact += 1
                if in_reviewed_course:
                    matched_sections_within_reviewed += 1

        scores = [float(r["icourse_score"]) for r in reviews if r.get("icourse_score") is not None]
        total_comments = sum(len(r.get("student_comments") or []) for r in reviews)
        with_summary = sum(1 for r in reviews if _is_non_empty(r.get("summary_text")))

        review_stats = {
            "source_id": (review_data.get("source") or {}).get("source_id"),
            "fetched_at": (review_data.get("source") or {}).get("fetched_at"),
            "total_review_entries": len(reviews),
            "unique_reviewed_courses": len(review_courses),
            "scored_entries": len(scores),
            "entries_with_summary": with_summary,
            "total_student_comments": total_comments,
            "avg_score": round(statistics.mean(scores), 2) if scores else None,
            "median_score": round(statistics.median(scores), 2) if scores else None,
            "catalog_course_coverage_count": len(matched_courses),
            "catalog_course_coverage_pct": _pct(len(matched_courses), len(unique_courses)),
            "catalog_section_exact_match_count": matched_sections_exact,
            "catalog_section_exact_match_pct": _pct(matched_sections_exact, total_sections),
            "catalog_section_course_match_count": matched_sections_course_only,
            "within_reviewed_courses_sections": sections_in_reviewed_courses,
            "within_reviewed_courses_exact_teacher_match": matched_sections_within_reviewed,
            "within_reviewed_courses_exact_teacher_pct": _pct(
                matched_sections_within_reviewed, sections_in_reviewed_courses
            ),
        }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "semester": catalog_data.get("semester") or {},
        "catalog_source": catalog_data.get("source") or {},
        "overview": {
            "total_sections": total_sections,
            "unique_courses": len(unique_courses),
            "total_meetings": total_meetings,
            "avg_meetings_per_section": round(total_meetings / total_sections, 2) if total_sections else 0.0,
            "unique_teachers": len(unique_teachers),
            "unique_departments": len(unique_depts),
            "unique_campuses": len(unique_campuses),
        },
        "completeness": completeness,
        "schedule_quality": {
            "sections_with_meetings": sections_with_meetings,
            "sections_with_meetings_pct": _pct(sections_with_meetings, total_sections),
            "missing_meetings_total": missing_meetings_total,
            "missing_meetings_pct": _pct(missing_meetings_total, total_sections),
            "missing_no_raw_text": sections_missing_no_raw,
            "missing_unparsed_raw_text": sections_missing_unparsed_raw,
            "non_contiguous_meetings": non_contiguous_meetings,
            "non_contiguous_meetings_pct": _pct(non_contiguous_meetings, total_meetings),
            "meetings_missing_room": meetings_missing_room,
            "meetings_missing_room_pct": _pct(meetings_missing_room, total_meetings),
            "weekday_distribution": {str(d): weekday_counter.get(d, 0) for d in range(1, 8)},
        },
        "education_distribution": edu_distribution,
        "top_departments": dept_distribution,
        "campus_distribution": campus_distribution,
        "review_coverage": review_stats,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """将统计结果渲染为可直接用于实验报告 2.1 节的 Markdown 报告。"""
    ov = report["overview"]
    sq = report["schedule_quality"]
    sem = report.get("semester") or {}
    src = report.get("catalog_source") or {}

    lines: list[str] = [
        f"# 2.1 真实教务与评课数据质量核验报告（{sem.get('code', 'unknown')}）",
        "",
        f"> 生成时间：`{report['generated_at']}`  ",
        f"> 教务数据源：`{src.get('source_id', '-')}`（抓取时间：`{src.get('fetched_at', '-')}`）  ",
        f"> 统计脚本：`python scripts/check_data_quality.py`",
        "",
        "## 一、数据量级总览",
        "",
        "| 统计指标 | 数值 | 说明 |",
        "| --- | ---: | --- |",
        f"| 有效教学班总数 | {ov['total_sections']:,} | 经 `fetch_ustc_catalog.py` 清洗并通过 Model 2A 校验 |",
        f"| 不重复课程数 | {ov['unique_courses']:,} | 按 `course_code` 去重 |",
        f"| 排课时段总数 | {ov['total_meetings']:,} | 写入 `section_meetings`（平均 {ov['avg_meetings_per_section']} 条/班） |",
        f"| 任课教师去重人数 | {ov['unique_teachers']:,} | 按班次 `instructors` 数组展开去重 |",
        f"| 开课单位数量 | {ov['unique_departments']:,} | 覆盖全校本/硕学院与公共教学中心 |",
        f"| 开课校区数量 | {ov['unique_campuses']:,} | 如东区、西区、高新园区、中区、苏州/先研院等 |",
        "",
        "## 二、培养层次分布",
        "",
        "| 培养层次 | 班次数 | 占比 |",
        "| --- | ---: | ---: |",
    ]
    for item in report["education_distribution"]:
        lines.append(f"| {item['label']} | {item['sections']:,} | {item['rate_pct']:.2f}% |")

    lines.extend(
        [
            "",
            "## 三、排课时段与周次质量分析",
            "",
            "| 质量维度 | 数值 | 占比 | 工程意义 |",
            "| --- | ---: | ---: | --- |",
            f"| 含有效结构化时段班次 | {sq['sections_with_meetings']:,} | {sq['sections_with_meetings_pct']:.2f}% | 可直接参与周课表渲染与 `SMALLINT[]` 冲突判定 |",
            f"| 缺失排课时段班次（合计） | {sq['missing_meetings_total']:,} | {sq['missing_meetings_pct']:.2f}% | 多为实习、讨论班、论文或待排课班次 |",
            f"| └─ 教务原始文本即为空 | {sq['missing_no_raw_text']:,} | {_pct(sq['missing_no_raw_text'], ov['total_sections']):.2f}% | 源站无排课信息，属数据自然特征 |",
            f"| └─ 有原始文本但未匹配正则 | {sq['missing_unparsed_raw_text']:,} | {_pct(sq['missing_unparsed_raw_text'], ov['total_sections']):.2f}% | 反映解析规则遗漏边界（越低越好） |",
            f"| 非连续周次时段（单双周/跳周） | {sq['non_contiguous_meetings']:,} | {sq['non_contiguous_meetings_pct']:.2f}% | 验证仅用 `INT4RANGE` 会误判，必须保留 `SMALLINT[]` 精确周次 |",
            f"| 教室字段缺失时段 | {sq['meetings_missing_room']:,} | {sq['meetings_missing_room_pct']:.2f}% | 允许 `room IS NULL`，前端展示兜底占位 |",
            "",
            "## 四、字段完整性统计",
            "",
            "| 字段 | 非空班次数 | 缺失班次数 | 完整率 |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for item in report["completeness"]:
        lines.append(
            f"| {item['label']} | {item['filled']:,} | {item['missing']:,} | {item['rate_pct']:.2f}% |"
        )

    lines.extend(
        [
            "",
            f"## 五、开课单位分布（Top {len(report['top_departments'])}）",
            "",
            "| 排名 | 开课单位 | 班次数 | 占比 |",
            "| ---: | --- | ---: | ---: |",
        ]
    )
    for idx, item in enumerate(report["top_departments"], start=1):
        lines.append(f"| {idx} | {item['department']} | {item['sections']:,} | {item['rate_pct']:.2f}% |")

    lines.extend(
        [
            "",
            "## 六、校区分布",
            "",
            "| 校区 | 班次数 | 占比 |",
            "| --- | ---: | ---: |",
        ]
    )
    for item in report["campus_distribution"]:
        lines.append(f"| {item['campus']} | {item['sections']:,} | {item['rate_pct']:.2f}% |")

    rc = report.get("review_coverage")
    if rc is not None:
        lines.extend(
            [
                "",
                "## 七、评课社区（`icourse.club`）覆盖率与口碑统计",
                "",
                f"> 评课快照源：`{rc.get('source_id') or '-'}`（抓取时间：`{rc.get('fetched_at') or '-'}`）",
                "",
                "| 统计指标 | 数值 | 说明 |",
                "| --- | ---: | --- |",
                f"| 评课记录总数（课程号 × 教师） | {rc['total_review_entries']:,} | 通过 `review-snapshot.schema.json` 校验 |",
                f"| 覆盖不重复课程数 | {rc['unique_reviewed_courses']:,} | 占当前学期全量课程 {rc['catalog_course_coverage_pct']:.2f}% |",
                f"| 含有效评分记录数 | {rc['scored_entries']:,} | 平均分 **{rc['avg_score'] if rc['avg_score'] is not None else '-'}** / 中位数 **{rc['median_score'] if rc['median_score'] is not None else '-'}**（满分 10） |",
                f"| 含 AI 总结/简介记录数 | {rc['entries_with_summary']:,} | 直接支撑 AI 选课顾问与卡片摘要 |",
                f"| 精选学生短评条数 | {rc['total_student_comments']:,} | 结构化保留评分、点赞数与优缺点提取 |",
                f"| 全量班次精确匹配 `(course_code, teacher)` | {rc['catalog_section_exact_match_count']:,} ({rc['catalog_section_exact_match_pct']:.2f}%) | 严禁拿其他教师评分顶替 |",
                f"| 已抓课程子集内精确教师命中率 | {rc['within_reviewed_courses_exact_teacher_match']:,} / {rc['within_reviewed_courses_sections']:,} ({rc['within_reviewed_courses_exact_teacher_pct']:.2f}%) | 在已抓取的课程范围内，与 2026 秋任课教师精确对齐的比例 |",
            ]
        )

    return "\n".join(lines) + "\n"


def print_console_summary(report: dict[str, Any]) -> None:
    ov = report["overview"]
    sq = report["schedule_quality"]
    print(f"=== 数据质量统计 ({(report.get('semester') or {}).get('code', '-')}) ===")
    print(
        f"班次={ov['total_sections']:,} | 课程={ov['unique_courses']:,} | "
        f"时段={ov['total_meetings']:,} | 教师={ov['unique_teachers']:,} | 单位={ov['unique_departments']:,}"
    )
    print(
        f"有效排课班次={sq['sections_with_meetings']:,} ({sq['sections_with_meetings_pct']:.2f}%) | "
        f"缺失时段={sq['missing_meetings_total']:,} ({sq['missing_meetings_pct']:.2f}%, "
        f"无原文本={sq['missing_no_raw_text']}, 未解析={sq['missing_unparsed_raw_text']})"
    )
    print(
        f"非连续周次时段={sq['non_contiguous_meetings']:,} ({sq['non_contiguous_meetings_pct']:.2f}%) | "
        f"缺教室时段={sq['meetings_missing_room']:,} ({sq['meetings_missing_room_pct']:.2f}%)"
    )
    print("培养层次分布:", ", ".join(f"{x['label']}={x['sections']}({x['rate_pct']}%)" for x in report["education_distribution"]))
    rc = report.get("review_coverage")
    if rc is not None:
        print(
            f"评课统计: 条目={rc['total_review_entries']} | 覆盖课程={rc['catalog_course_coverage_count']}/{ov['unique_courses']} "
            f"({rc['catalog_course_coverage_pct']}%) | 全量班次精确匹配={rc['catalog_section_exact_match_count']} "
            f"({rc['catalog_section_exact_match_pct']}%) | 子集精确命中={rc['within_reviewed_courses_exact_teacher_pct']}%"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="统计中科大教务开课数据与评课社区快照的数据质量与覆盖率")
    parser.add_argument(
        "--catalog",
        type=Path,
        default=PROJECT_ROOT / "data" / "catalog-2026-fall.json",
        help="Model 2A 开课快照 JSON 路径（默认 data/catalog-2026-fall.json）",
    )
    parser.add_argument(
        "--reviews",
        type=Path,
        default=None,
        help="Model 2B 评课快照 JSON 路径（若省略且 data/reviews-2026-fall.json 存在则自动加载）",
    )
    parser.add_argument("--from-db", action="store_true", help="直接连接本地 PostgreSQL 统计已入库数据")
    parser.add_argument("--semester", default="2026-Fall", help="配合 --from-db 使用的学期短码")
    parser.add_argument("--top-depts", type=int, default=15, help="展示开课量前 N 的学院/单位（默认 15）")
    parser.add_argument("--markdown-out", type=Path, default=None, help="导出 Markdown 质量报告路径")
    parser.add_argument("--json-out", type=Path, default=None, help="导出结构化 JSON 指标路径")
    args = parser.parse_args()

    review_data: dict[str, Any] | None = None
    if args.from_db:
        catalog_data, review_data = load_from_db(args.semester)
    else:
        if not args.catalog.is_file():
            print(f"[FAIL] 未找到开课快照: {args.catalog}", file=sys.stderr)
            print("提示：可先运行 `python scripts/fetch_ustc_catalog.py --semester-id 461 --semester-code 2026-Fall`", file=sys.stderr)
            return 1
        catalog_data = json.loads(args.catalog.read_text(encoding="utf-8"))
        review_path = args.reviews
        if review_path is None:
            candidate = PROJECT_ROOT / "data" / "reviews-2026-fall.json"
            if candidate.is_file():
                review_path = candidate
        if review_path is not None:
            if not review_path.is_file():
                print(f"[FAIL] 未找到评课快照: {review_path}", file=sys.stderr)
                return 1
            review_data = json.loads(review_path.read_text(encoding="utf-8"))

    report = analyze_catalog_and_reviews(catalog_data, review_data, top_depts=args.top_depts)
    print_console_summary(report)

    if args.markdown_out is not None:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(render_markdown_report(report), encoding="utf-8")
        print(f"[OK] 已写入 Markdown 报告到 {args.markdown_out}")

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已写入 JSON 统计到 {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
