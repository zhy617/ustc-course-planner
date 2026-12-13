"""基于 Model 1/2/3/4 统一契约的可重复演示种子导入器。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg

from app.db import transaction
from app.services.importers import (
    import_catalog_snapshot,
    import_review_snapshot,
    import_student_profile,
    sync_rule_templates_to_db,
)
from app.services.rule_loader import DEFAULT_RULES_DIR


def build_demo_catalog_snapshot() -> dict[str, Any]:
    """构造同时包含真实 0854 研究生课程与 docs/team-plan.md 六项验收课程的 Model 2A 快照。"""
    w1_8 = list(range(1, 9))
    w1_16 = list(range(1, 17))
    return {
        "schema_version": "1.0",
        "semester": {
            "ustc_semester_id": 461,
            "code": "2026-Fall",
            "name": "2026年秋季学期",
            "start_date": "2026-08-30",
            "end_date": "2027-01-15",
        },
        "source": {
            "source_id": "catalog-2026fa-demo",
            "title": "2026 秋季学期演示开课快照（含 0854 真实课程与 6 项验收样例）",
            "url": "https://catalog.ustc.edu.cn/api/teach/lesson/list-for-teach/461",
            "fetched_at": "2026-12-13T15:00:00+08:00",
            "notes": "用于新架构端到端联调与 6 项核心验收测试",
        },
        "sections": [
            {
                "section_id": "X01",
                "course_code": "X",
                "course_name": "数据科学导论",
                "section_no": "01",
                "credits": 3.0,
                "instructors": ["张老师"],
                "department": "人工智能与数据科学学院",
                "campus": "东区",
                "education_level": "grad",
                "capacity": 80,
                "meetings": [{"weekday": 1, "start_period": 1, "end_period": 2, "weeks": w1_8, "room": "5201", "instructor": "张老师"}],
            },
            {
                "section_id": "X02",
                "course_code": "X",
                "course_name": "数据科学导论",
                "section_no": "02",
                "credits": 3.0,
                "instructors": ["李老师"],
                "department": "人工智能与数据科学学院",
                "campus": "东区",
                "education_level": "grad",
                "capacity": 80,
                "meetings": [{"weekday": 2, "start_period": 1, "end_period": 2, "weeks": w1_8, "room": "5202", "instructor": "李老师"}],
            },
            {
                "section_id": "Y01",
                "course_code": "Y",
                "course_name": "量子计算概论",
                "section_no": "01",
                "credits": 2.0,
                "instructors": ["陈老师"],
                "department": "物理学院",
                "campus": "东区",
                "education_level": "grad",
                "capacity": 60,
                "meetings": [{"weekday": 3, "start_period": 3, "end_period": 4, "weeks": w1_8, "room": "2304", "instructor": "陈老师"}],
            },
            {
                "section_id": "Z01",
                "course_code": "Z",
                "course_name": "高级计算机系统实验",
                "section_no": "01",
                "credits": 2.0,
                "instructors": ["王老师"],
                "department": "计算机科学与技术学院",
                "campus": "高新区",
                "education_level": "grad",
                "capacity": 40,
                "meetings": [{"weekday": 4, "start_period": 3, "end_period": 4, "weeks": w1_8, "room": "GT-B203", "instructor": "王老师"}],
            },
            {
                "section_id": "COMP6108P.01",
                "course_code": "COMP6108P",
                "course_name": "高级数据库系统",
                "section_no": "01",
                "credits": 3.5,
                "instructors": ["金老师"],
                "department": "计算机科学与技术学院",
                "campus": "高新区",
                "education_level": "grad",
                "capacity": 100,
                "meetings": [{"weekday": 4, "start_period": 1, "end_period": 3, "weeks": w1_16, "room": "GT-C204", "instructor": "金老师"}],
            },
            {
                "section_id": "DSCI6002P.01",
                "course_code": "DSCI6002P",
                "course_name": "深度学习",
                "section_no": "01",
                "credits": 4.0,
                "instructors": ["张老师"],
                "department": "人工智能与数据科学学院",
                "campus": "高新区",
                "education_level": "grad",
                "capacity": 120,
                "meetings": [{"weekday": 2, "start_period": 3, "end_period": 5, "weeks": w1_16, "room": "GT-B102", "instructor": "张老师"}],
            },
            {
                "section_id": "CS201-01",
                "course_code": "CS201",
                "course_name": "操作系统原理",
                "section_no": "01",
                "credits": 4.0,
                "instructors": ["周老师"],
                "department": "计算机科学与技术学院",
                "campus": "西区",
                "education_level": "grad",
                "capacity": 100,
                "meetings": [{"weekday": 1, "start_period": 1, "end_period": 2, "weeks": w1_16, "room": "3201", "instructor": "周老师"}],
            },
            {
                "section_id": "MATH301-01",
                "course_code": "MATH301",
                "course_name": "实变函数",
                "section_no": "01",
                "credits": 4.0,
                "instructors": ["吴老师"],
                "department": "数学科学学院",
                "campus": "东区",
                "education_level": "grad",
                "capacity": 90,
                "meetings": [{"weekday": 2, "start_period": 1, "end_period": 2, "weeks": w1_8, "room": "5103", "instructor": "吴老师"}],
            },
            {
                "section_id": "SEM101-W9",
                "course_code": "SEM101",
                "course_name": "学科前沿专题讲座",
                "section_no": "01",
                "credits": 1.0,
                "instructors": ["赵老师"],
                "department": "教务处",
                "campus": "东区",
                "education_level": "grad",
                "capacity": 120,
                "meetings": [{"weekday": 2, "start_period": 1, "end_period": 2, "weeks": [9], "room": "水上报告厅", "instructor": "赵老师"}],
            },
            {
                "section_id": "SEM101-W8",
                "course_code": "SEM101",
                "course_name": "学科前沿专题讲座",
                "section_no": "02",
                "credits": 1.0,
                "instructors": ["赵老师"],
                "department": "教务处",
                "campus": "东区",
                "education_level": "grad",
                "capacity": 120,
                "meetings": [{"weekday": 2, "start_period": 1, "end_period": 2, "weeks": [8], "room": "水上报告厅", "instructor": "赵老师"}],
            },
        ],
    }


def build_demo_review_snapshot() -> dict[str, Any]:
    """构造 Model 2B 评课社区演示快照。"""
    return {
        "schema_version": "1.0",
        "source": {
            "source_id": "icourse-2026fa-demo",
            "title": "USTC 评课社区模拟口碑与学生槽点快照",
            "url": "https://icourse.club/",
            "fetched_at": "2026-12-13T15:00:00+08:00",
        },
        "reviews": [
            {
                "course_code": "X",
                "course_name": "数据科学导论",
                "instructor_name": "张老师",
                "icourse_url": "https://icourse.club/",
                "icourse_score": 8.4,
                "review_count": 96,
                "workload_tag": "作业适中",
                "grading_tag": "给分较好",
                "student_comments": [
                    {
                        "semester": "2025秋",
                        "rating": 9,
                        "pros": "讲课逻辑清晰，Python 实战案例接地气",
                        "criticism": "周一早八偶尔随堂点名，起不来慎重",
                        "content": "讲课逻辑清晰，但周一早八偶尔点名。",
                    }
                ],
            },
            {
                "course_code": "X",
                "course_name": "数据科学导论",
                "instructor_name": "李老师",
                "icourse_url": "https://icourse.club/",
                "icourse_score": 9.1,
                "review_count": 142,
                "workload_tag": "作业较少",
                "grading_tag": "给分奶",
                "student_comments": [
                    {
                        "semester": "2025秋",
                        "rating": 10,
                        "pros": "课件清晰，不点名，优秀率给满",
                        "criticism": "热门班次二轮很难捡漏",
                        "content": "课件清晰不点名，但非常热门。",
                    }
                ],
            },
            {
                "course_code": "COMP6108P",
                "course_name": "高级数据库系统",
                "instructor_name": "金老师",
                "icourse_url": "https://icourse.club/",
                "icourse_score": 8.7,
                "review_count": 64,
                "workload_tag": "项目偏重",
                "grading_tag": "优秀率合理",
                "student_comments": [
                    {
                        "semester": "2025秋",
                        "rating": 9,
                        "pros": "PostgreSQL 建模、事务与查询调优实战收获大",
                        "criticism": "期末项目和期末考时间紧凑，建议提前分工",
                        "content": "项目实战收获大，期末节奏较紧。",
                    }
                ],
            },
            {
                "course_code": "DSCI6002P",
                "course_name": "深度学习",
                "instructor_name": "张老师",
                "icourse_url": "https://icourse.club/",
                "icourse_score": 8.9,
                "review_count": 76,
                "workload_tag": "作业适中",
                "grading_tag": "给分较好",
                "student_comments": [
                    {
                        "semester": "2025秋",
                        "rating": 9,
                        "pros": "覆盖前沿大模型与架构演进，大作业自由度高",
                        "criticism": "后半学期实验吃显存，需提前准备算力",
                        "content": "前沿内容丰富，后半学期实验需要 GPU 算力。",
                    }
                ],
            },
        ],
    }


def seed_demo_plan(
    conn: psycopg.Connection,
    *,
    rules_dir: Path = DEFAULT_RULES_DIR,
) -> dict[str, Any]:
    """一键清空演示状态并按 Model 1/2/3/4 完整链路导入规则、开课、评课、资格与双人共享计划。"""
    with transaction(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                TRUNCATE TABLE
                    member_busy_slots,
                    member_locked_sections,
                    member_completed_courses,
                    plan_members,
                    shared_plans,
                    eligibility_rules,
                    course_reviews,
                    section_meetings,
                    sections,
                    courses,
                    rule_constraints,
                    rule_pools,
                    rule_templates,
                    source_records
                RESTART IDENTITY CASCADE;
                """
            )

    synced_rules = sync_rule_templates_to_db(conn, rules_dir=rules_dir)
    catalog_stats = import_catalog_snapshot(conn, build_demo_catalog_snapshot())
    reviews_count = import_review_snapshot(conn, build_demo_review_snapshot())

    with transaction(conn):
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO source_records (source_id, title, applicable_scope, verified_at) VALUES
                    ('rule-A', '2026 秋季选课规则（人工智能与数据科学学院口径）', '085410 · 2026-Fall', '2026-12-13'),
                    ('rule-B', '2026 秋季选课规则（计算机科学与技术学院口径）', '085404 · 2026-Fall', '2026-12-13');
                """
            )
            cur.execute(
                """
                INSERT INTO shared_plans (plan_id, title, semester, target_course_code)
                VALUES ('demo-plan', '甲乙跨专业同修计划（2026秋 · AI×CS）', '2026-Fall', 'X');
                """
            )
            cur.execute(
                """
                INSERT INTO eligibility_rules (template_id, course_code, section_id, eligibility_status, rule_detail, source_id) VALUES
                    ('ustc/grad/0854/085410-ai-saids-2025', 'X', NULL, 'allowed', '本院系选修课，允许选修', 'rule-A'),
                    ('ustc/grad/0854/085404-cs-2025', 'X', NULL, 'allowed', '同属 0854 类别开放跨选', 'rule-B'),
                    ('ustc/grad/0854/085410-ai-saids-2025', 'Y', NULL, 'allowed', '跨院系开放选修', 'rule-A'),
                    ('ustc/grad/0854/085410-ai-saids-2025', 'Z', NULL, 'allowed', '允许跨选', 'rule-A'),
                    ('ustc/grad/0854/085404-cs-2025', 'Z', NULL, 'denied', '机位受限，本轮不对计算机技术方向开放', 'rule-B'),
                    ('ustc/grad/0854/085410-ai-saids-2025', 'COMP6108P', NULL, 'allowed', '0854 同类别跨领域，导师签字可认证为专业选修', 'rule-A'),
                    ('ustc/grad/0854/085404-cs-2025', 'COMP6108P', NULL, 'allowed', '计算机技术领域专业基础课', 'rule-B'),
                    ('ustc/grad/0854/085410-ai-saids-2025', 'DSCI6002P', NULL, 'allowed', '人工智能领域专业基础课', 'rule-A'),
                    ('ustc/grad/0854/085404-cs-2025', 'DSCI6002P', NULL, 'allowed', '计算机技术领域专业基础课', 'rule-B');
                """
            )

    member_a_profile = {
        "schema_version": "1.0",
        "profile": {
            "member_key": "A",
            "nickname": "甲（人工智能专硕 085410）",
            "degree_level": "master_prof",
            "college": "人工智能与数据科学学院",
            "major_name": "人工智能",
            "cohort_year": 2025,
        },
        "academic_rules": {
            "rule_template_id": "ustc/grad/0854/085410-ai-saids-2025",
            "custom_rules": [],
            "rule_overrides": [],
            "course_overrides": {
                "X": {"target_pool": "domain_elective", "approval_status": "not_required"},
                "Y": {"target_pool": "domain_elective", "approval_status": "not_required"},
                "COMP6108P": {
                    "tags": ["cross_major_elective"],
                    "approval_status": "pending_advisor",
                    "note": "外专业课程认证专业选修（占 2 门上限）",
                },
            },
        },
        "completed_courses": [
            {"code": "MARX6102U", "name": "新时代中国特色社会主义理论与实践", "credits": 2.0, "score": 88, "semester": "2025-Fall"},
            {"code": "INFO6101P", "name": "矩阵分析与应用", "credits": 3.0, "score": 86, "semester": "2025-Fall"},
        ],
        "completed_milestones": [],
        "schedule": {
            "semester": "2026-Fall",
            "locked_section_ids": ["CS201-01"],
            "wishlist_course_codes": ["X", "COMP6108P"],
            "busy_slots": [
                {
                    "label": "实验室组会",
                    "weekday": 3,
                    "start_period": 6,
                    "end_period": 7,
                    "weeks": list(range(1, 17)),
                    "hard": True,
                }
            ],
        },
        "preferences": {
            "avoid_early_8am": True,
            "preferred_campuses": ["高新区", "东区"],
            "min_icourse_score": 8.0,
        },
    }

    member_b_profile = {
        "schema_version": "1.0",
        "profile": {
            "member_key": "B",
            "nickname": "乙（计算机技术专硕 085404）",
            "degree_level": "master_prof",
            "college": "计算机科学与技术学院",
            "major_name": "计算机技术",
            "cohort_year": 2025,
        },
        "academic_rules": {
            "rule_template_id": "ustc/grad/0854/085404-cs-2025",
            "custom_rules": [],
            "rule_overrides": [],
            "course_overrides": {
                "X": {"tags": ["cross_major_elective"], "approval_status": "approved"},
                "Y": {"tags": ["cross_major_elective"], "approval_status": "pending_advisor"},
            },
        },
        "completed_courses": [
            {"code": "MARX6102U", "name": "新时代中国特色社会主义理论与实践", "credits": 2.0, "score": 90, "semester": "2025-Fall"},
            {"code": "COMP6002P", "name": "组合数学", "credits": 3.0, "score": 84, "semester": "2025-Fall"},
        ],
        "completed_milestones": [],
        "schedule": {
            "semester": "2026-Fall",
            "locked_section_ids": [],
            "wishlist_course_codes": ["X", "COMP6108P"],
            "busy_slots": [],
        },
        "preferences": {
            "avoid_early_8am": False,
            "preferred_campuses": ["高新区", "东区"],
        },
    }

    import_student_profile(conn, "demo-plan", "A", member_a_profile, rules_dir=rules_dir)
    import_student_profile(conn, "demo-plan", "B", member_b_profile, rules_dir=rules_dir)

    return {
        "rule_templates": len(synced_rules),
        "catalog": catalog_stats,
        "reviews": reviews_count,
        "plan_id": "demo-plan",
    }
