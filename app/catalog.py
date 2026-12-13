"""课程目录兼容导出入口（实际 SQL 访问位于 app.repositories.catalog_repo）。"""

from app.repositories.catalog_repo import (
    fetch_meetings_by_section_ids,
    list_course_reviews,
    list_courses_for_semester,
    list_eligibility_rules,
    list_sections_with_meetings,
)

__all__ = [
    "fetch_meetings_by_section_ids",
    "list_course_reviews",
    "list_courses_for_semester",
    "list_eligibility_rules",
    "list_sections_with_meetings",
]
