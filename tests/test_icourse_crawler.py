"""USTC 评课社区（icourse.club）爬虫解析与 Model 2B 契约校验单元测试。"""

from __future__ import annotations

import json
from pathlib import Path

from app.services.catalog_review_validator import validate_review_snapshot
from scripts.fetch_icourse_reviews import (
    build_review_snapshot,
    load_targets_from_catalog,
    normalize_course_code,
    parse_course_detail,
    parse_icourse_datetime,
    parse_search_results,
    split_title_course_and_instructors,
)

SAMPLE_SEARCH_HTML = """
<div class="container">
  <div class="ud-pd-md dashed">
    <div class="row">
      <div class="col-md-12 col-xs-12">
        <a class="px16" href="/course/12763/">高级数据库系统（金培权）</a>
        <span class="yexi-course-materials-badge" style="display:none"
              data-course-code="COMP6108P"
              data-course-series="COMP6108P01"></span>
        <div class="ud-pd-sm blue">
          <span class="rl-pd-sm h4">9.1</span><span class="text-muted px12">(58 人评价)</span>
        </div>
        <ul class="text-muted list-inline list-unstyled">
          <li class="right-mg-md">课程难度：中等</li>
          <li class="right-mg-md">作业多少：中等</li>
          <li class="right-mg-md">给分好坏：超好</li>
          <li class="right-mg-md">收获大小：很多</li>
        </ul>
      </div>
    </div>
  </div>
  <div class="ud-pd-md dashed">
    <div class="row">
      <div class="col-md-12 col-xs-12">
        <a class="px16" href="/course/19151/">高级数据库系统（李金龙、张明）</a>
        <span class="yexi-course-materials-badge" style="display:none"
              data-course-code="COMP6108P"
              data-course-series="COMP6108P02"></span>
        <div class="ud-pd-sm blue">
          <span class="rl-pd-sm h4"><span class="text-muted px12">暂无评价</span>
        </div>
        <ul class="text-muted list-inline list-unstyled">
          <li class="right-mg-md">课程难度：你猜</li>
          <li class="right-mg-md">作业多少：你猜</li>
          <li class="right-mg-md">给分好坏：你猜</li>
        </ul>
      </div>
    </div>
  </div>
  <nav><ul class="pagination"><li class="active"><a href="#">1</a></li></ul></nav>
</div>
"""

SAMPLE_DETAIL_HTML = """
<div class="col-md-8 inline-h3">
  <span class="blue h3">高级数据库系统</span><span class="h3 blue mobile">（金培权）</span>
  <span class="small grey">2026秋 &nbsp;课程号：COMP6108P01</span>
  <div class="desktop ud-pd-sm blue">
    <span class="rl-pd-sm h4">9.1</span><span class="rl-pd-sm text-muted">(58人评价)</span>
  </div>
  <ul class="text-muted list-inline list-unstyled ud-pd-sm">
    <li class="right-mg-md">课程难度：中等</li>
    <li class="right-mg-md">作业多少：中等</li>
    <li class="right-mg-md">给分好坏：超好</li>
    <li class="right-mg-md">收获大小：很多</li>
  </ul>
  <span class="yexi-course-materials" data-course-code="COMP6108P"></span>
  <div class="showmore-text" id="course-intro"><p>经典关系数据库系统简介。</p></div>
  <div class="showmore-text" id="course-summary"><div><h3>课程内容</h3><p>金老师讲解清晰，重点覆盖存储、索引与事务。</p></div></div>
  <!-- 点评开始 -->
  <div class="ud-pd-md dashed review" id="review-89996">
    <div class="blue ud-pd-sm">
      <span class="glyphicon glyphicon-star" aria-hidden="true"></span>
      <span class="glyphicon glyphicon-star" aria-hidden="true"></span>
      <span class="glyphicon glyphicon-star" aria-hidden="true"></span>
      <span class="glyphicon glyphicon-star" aria-hidden="true"></span>
      <span class="glyphicon glyphicon-star-half" aria-hidden="true"></span>
      <span class="left-pd-md">2024秋</span>
    </div>
    <div class="review-content ck-content" id="review-content-89996">
      <div><p>讲得很清晰，给分超好非常推荐。唯一槽点是期末实验工作量略大，建议早点动手。</p></div>
    </div>
    <div class="bm-pd-md grey" id="review-89996">
      <span class="small localtime" style="display: none;">01/14/2025 15:36:56</span>
      <span id="review-upvote-count-89996">34</span>
    </div>
  </div>
</div>
"""


def test_parse_search_results_and_placeholder_tags():
    items = parse_search_results(SAMPLE_SEARCH_HTML)
    assert len(items) == 2

    first = items[0]
    assert first["icourse_page_id"] == 12763
    assert first["course_code"] == "COMP6108P"
    assert first["course_name"] == "高级数据库系统"
    assert first["instructors"] == ["金培权"]
    assert first["icourse_score"] == 9.1
    assert first["review_count"] == 58
    assert first["workload_tag"] == "中等"
    assert first["grading_tag"] == "超好"

    second = items[1]
    assert second["instructors"] == ["李金龙", "张明"]
    assert second["icourse_score"] is None
    assert second["review_count"] == 0
    assert second["workload_tag"] is None
    assert second["grading_tag"] is None


def test_parse_course_detail_extracts_ai_summary_and_comments():
    detail = parse_course_detail(SAMPLE_DETAIL_HTML, page_id=12763, known_codes={"COMP6108P"})
    assert detail["course_code"] == "COMP6108P"
    assert detail["course_name"] == "高级数据库系统"
    assert detail["instructors"] == ["金培权"]
    assert detail["icourse_score"] == 9.1
    assert detail["review_count"] == 58
    assert detail["workload_tag"] == "中等"
    assert detail["grading_tag"] == "超好"
    assert "金老师讲解清晰" in (detail["summary_text"] or "")

    assert len(detail["student_comments"]) == 1
    cmt = detail["student_comments"][0]
    assert cmt["review_post_id"] == "icourse-89996"
    assert cmt["semester"] == "2024秋"
    assert cmt["rating"] == 9.0
    assert cmt["likes"] == 34
    assert cmt["posted_at"] == "2025-01-14"
    assert cmt["pros"] is not None
    assert cmt["criticism"] is not None


def test_build_review_snapshot_deduplicates_and_validates():
    entries = parse_search_results(SAMPLE_SEARCH_HTML)
    entries.append(parse_course_detail(SAMPLE_DETAIL_HTML, page_id=12763))
    snapshot = build_review_snapshot(entries, source_id="icourse-unit-test")

    validate_review_snapshot(snapshot)
    pairs = {(r["course_code"], r["instructor_name"]): r for r in snapshot["reviews"]}
    assert set(pairs.keys()) == {
        ("COMP6108P", "金培权"),
        ("COMP6108P", "李金龙"),
        ("COMP6108P", "张明"),
    }
    # 重复的 (COMP6108P, 金培权) 应优先保留带 AI 总结与短评的详情页版本
    jin = pairs[("COMP6108P", "金培权")]
    assert jin["summary_text"] is not None
    assert len(jin["student_comments"]) == 1


def test_helpers_normalize_code_title_and_datetime():
    assert split_title_course_and_instructors("组合数学（张三、李四）") == ("组合数学", ["张三", "李四"])
    assert normalize_course_code("COMP6108P01", {"COMP6108P"}) == "COMP6108P"
    assert normalize_course_code("022063.01", {"022063"}) == "022063"
    assert parse_icourse_datetime("01/14/2025 15:36:56") == "2025-01-14"
    assert parse_icourse_datetime("invalid") is None


def test_load_targets_from_catalog(tmp_path: Path):
    sample_catalog = {
        "sections": [
            {"course_code": "COMP6108P", "department": "计算机科学与技术系", "education_level": "grad", "instructors": ["金培权"]},
            {"course_code": "COMP6108P", "department": "计算机科学与技术系", "education_level": "grad", "instructors": ["谢兴生"]},
            {"course_code": "MATH1006", "department": "数学科学学院", "education_level": "undergrad", "instructors": ["王老师"]},
        ]
    }
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps(sample_catalog, ensure_ascii=False), encoding="utf-8")

    targets, all_codes = load_targets_from_catalog(p, education_level="grad", limit=10)
    assert all_codes == {"COMP6108P", "MATH1006"}
    assert targets == [("COMP6108P", {"金培权", "谢兴生"})]
