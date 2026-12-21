"""数据质量与评课覆盖率核验脚本（scripts/check_data_quality.py）单元测试。"""

from __future__ import annotations

from scripts.check_data_quality import analyze_catalog_and_reviews, render_markdown_report


def test_analyze_catalog_and_reviews_metrics_and_markdown():
    catalog = {
        "semester": {"code": "2026-Fall", "name": "2026年秋季学期"},
        "source": {"source_id": "test-catalog", "title": "测试快照", "fetched_at": "2026-12-21T00:00:00Z"},
        "sections": [
            {
                "section_id": "COMP6108P.01",
                "course_code": "COMP6108P",
                "course_name": "高级数据库系统",
                "course_name_en": "Advanced Database Systems",
                "section_no": "01",
                "credits": 3.5,
                "instructors": ["金培权"],
                "department": "计算机科学与技术系",
                "campus": "高新园区",
                "education_level": "grad",
                "course_category": "研究生课程",
                "course_type": "理论实验课",
                "exam_mode": "考试",
                "teach_lang": "中文",
                "capacity": 120,
                "enrolled_count": 98,
                "raw_schedule_text": "1~5,7~15周 GT-B102 :2(3,4) 金培权",
                "meetings": [
                    {"weekday": 2, "start_period": 3, "end_period": 4, "weeks": [1, 2, 3, 4, 5, 7, 8], "room": "GT-B102"}
                ],
            },
            {
                "section_id": "COMP6108P.02",
                "course_code": "COMP6108P",
                "course_name": "高级数据库系统",
                "course_name_en": None,
                "section_no": "02",
                "credits": 3.5,
                "instructors": ["未知老师"],
                "department": "计算机科学与技术系",
                "campus": "高新园区",
                "education_level": "grad",
                "raw_schedule_text": None,
                "meetings": [],
            },
            {
                "section_id": "MATH1006.01",
                "course_code": "MATH1006",
                "course_name": "数学分析(B1)",
                "section_no": "01",
                "credits": 6.0,
                "instructors": ["王老师"],
                "department": "数学科学学院",
                "campus": "东区",
                "education_level": "undergrad",
                "raw_schedule_text": "特殊排课格式",
                "meetings": [],
            },
        ],
    }
    reviews = {
        "source": {"source_id": "test-reviews", "title": "测试评课", "fetched_at": "2026-12-21T00:00:00Z"},
        "reviews": [
            {
                "course_code": "COMP6108P",
                "course_name": "高级数据库系统",
                "instructor_name": "金培权",
                "icourse_score": 9.1,
                "review_count": 58,
                "summary_text": "讲解清晰，给分很好。",
                "student_comments": [{"content": "非常推荐"}],
            }
        ],
    }

    report = analyze_catalog_and_reviews(catalog, reviews, top_depts=5)

    assert report["overview"]["total_sections"] == 3
    assert report["overview"]["unique_courses"] == 2
    assert report["overview"]["total_meetings"] == 1

    sq = report["schedule_quality"]
    assert sq["sections_with_meetings"] == 1
    assert sq["missing_meetings_total"] == 2
    assert sq["missing_no_raw_text"] == 1
    assert sq["missing_unparsed_raw_text"] == 1
    assert sq["non_contiguous_meetings"] == 1

    rc = report["review_coverage"]
    assert rc is not None
    assert rc["catalog_course_coverage_count"] == 1
    assert rc["catalog_course_coverage_pct"] == 50.0
    assert rc["catalog_section_exact_match_count"] == 1
    assert rc["within_reviewed_courses_sections"] == 2
    assert rc["within_reviewed_courses_exact_teacher_match"] == 1
    assert rc["within_reviewed_courses_exact_teacher_pct"] == 50.0
    assert rc["avg_score"] == 9.1

    md = render_markdown_report(report)
    assert "2026-Fall" in md
    assert "非连续周次时段" in md
    assert "评课社区" in md
