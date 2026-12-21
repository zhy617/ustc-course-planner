"""抓取中国科大评课社区（icourse.club）真实评分、标签与精选短评并转为 Model 2B ReviewSnapshot JSON。

用法示例：
  # 1. 按 2026 秋教务快照中的课程号批量抓取（默认前 30 门课，含详情页 AI 总结与短评）
  python scripts/fetch_icourse_reviews.py --catalog data/catalog-2026-fall.json --limit 30

  # 2. 指定若干课程号抓取并直接导入 PostgreSQL
  python scripts/fetch_icourse_reviews.py --course-codes COMP6108P,COMP6001P,DSCI6002P --import-db

  # 3. 快速模式（仅抓搜索列表评分、评价人数与作业/给分标签，不抓详情页短评）
  python scripts/fetch_icourse_reviews.py --catalog data/catalog-2026-fall.json --limit 100 --skip-details

  # 4. 校验通过后也可通过 Flask CLI 导入
  flask --app app import-reviews data/reviews-2026-fall.json
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html as html_lib
import json
from pathlib import Path
import re
import sys
import time
from typing import Any
from urllib import parse as urllib_parse
from urllib import request as urllib_request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db import connect_db
from app.services.catalog_review_validator import validate_review_snapshot
from app.services.importers import import_review_snapshot

ICOURSE_BASE_URL = "https://icourse.club"
SEARCH_URL_TMPL = f"{ICOURSE_BASE_URL}/search/?q={{query}}&page={{page}}"
COURSE_URL_TMPL = f"{ICOURSE_BASE_URL}/course/{{page_id}}/"

PLACEHOLDER_TAGS = {"你猜", "暂无", "-", ""}

SEARCH_ITEM_SPLIT_RE = re.compile(r'<div\s+class="ud-pd-md\s+dashed"\s*>')
COURSE_LINK_RE = re.compile(r'<a[^>]*href="/course/(?P<id>\d+)/"[^>]*>(?P<title>.*?)</a>', re.S)
DATA_COURSE_CODE_RE = re.compile(r'data-course-code="(?P<code>[^"]+)"')
COURSE_CODE_TEXT_RE = re.compile(r"课程号[：:]\s*(?P<code>[A-Za-z0-9._-]+)")
SCORE_AND_COUNT_RE = re.compile(
    r'<span[^>]*class="[^"]*rl-pd-sm[^"]*h4[^"]*"[^>]*>\s*(?P<score>\d+(?:\.\d+)?)\s*</span>'
    r'.*?\(\s*(?P<count>\d+)\s*人评价\s*\)',
    re.S,
)
TAG_WORKLOAD_RE = re.compile(r"作业(?:多少)?[：:]\s*(?P<val>[^<\s]+)")
TAG_GRADING_RE = re.compile(r"给分(?:好坏)?[：:]\s*(?P<val>[^<\s]+)")
TITLE_H3_RE = re.compile(
    r'<span\s+class="blue\s+h3"[^>]*>(?P<name>.*?)</span>\s*'
    r'<span\s+class="h3\s+blue\s+mobile"[^>]*>(?P<teacher>.*?)</span>',
    re.S,
)
REVIEW_BLOCK_SPLIT_RE = re.compile(r'<div\s+class="ud-pd-md\s+dashed\s+review"\s+id="review-(?P<post_id>\d+)"[^>]*>')
REVIEW_SEMESTER_RE = re.compile(r'<span\s+class="left-pd-md"[^>]*>(?P<sem>[^<]+)</span>')
LOCALTIME_RE = re.compile(r'<span[^>]*class="[^"]*localtime[^"]*"[^>]*>(?P<dt>\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})</span>')
TAG_STRIP_RE = re.compile(r"<[^>]+>")
SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)

PROS_HINTS = ("推荐", "给分", "收获", "讲得好", "清晰", "生动", "幽默", "很好", "奶", "优秀", "实用", "干货")
CRITICISM_HINTS = ("坑", "槽点", "难", "作业多", "实验", "点名", "考勤", "枯燥", "劝退", "慎选", "严", "压力", "吃力", "卷")


def strip_html_text(raw_html: str) -> str:
    """去除 HTML 标签并折叠多余空白，返回干净纯文本。"""
    if not raw_html:
        return ""
    cleaned = SCRIPT_STYLE_RE.sub(" ", raw_html)
    cleaned = re.sub(r"</?(?:p|div|br|li|h[1-6]|tr)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = TAG_STRIP_RE.sub("", cleaned)
    cleaned = html_lib.unescape(cleaned)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in cleaned.splitlines()]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines).strip()


def normalize_tag(val: str | None) -> str | None:
    """规范化作业量/给分标签，过滤评课社区占位文案（如 '你猜'）。"""
    if val is None:
        return None
    cleaned = val.strip()
    if cleaned in PLACEHOLDER_TAGS:
        return None
    return cleaned


def normalize_course_code(raw_code: str | None, known_codes: set[str] | None = None) -> str | None:
    """将评课页课程号（如 COMP6108P01 或 COMP6108P）规整为标准课程号。"""
    if not raw_code:
        return None
    code = raw_code.strip()
    if not code:
        return None
    if known_codes and code in known_codes:
        return code
    if "." in code:
        prefix = code.split(".", 1)[0]
        if not known_codes or prefix in known_codes:
            return prefix
    # 评课社区详情页常把班号 01/02 直接拼在课程号末尾（如 COMP6108P01）
    if len(code) > 2 and code[-2:].isdigit():
        trimmed = code[:-2]
        if known_codes and trimmed in known_codes:
            return trimmed
        if not known_codes and re.search(r"[A-Za-z]$", trimmed):
            return trimmed
    return code


def split_title_course_and_instructors(title_text: str) -> tuple[str, list[str]]:
    """从 '高级数据库系统（金培权）' 或 '数学分析（张三、李四）' 提取课程名与教师列表。"""
    text = strip_html_text(title_text)
    if not text:
        return "", []
    m = re.match(r"^(?P<name>.+?)\s*[（(](?P<teachers>[^（）()]+)[）)]\s*$", text)
    if not m:
        return text, []
    course_name = m.group("name").strip()
    raw_teachers = m.group("teachers").strip()
    instructors = [
        t.strip()
        for t in re.split(r"[、,，/;&]+|\s+", raw_teachers)
        if t.strip()
    ]
    return course_name, instructors


def parse_icourse_datetime(raw: str | None) -> str | None:
    """将评课社区的 'MM/DD/YYYY HH:MM:SS' 转为 ISO 日期 'YYYY-MM-DD'。"""
    if not raw:
        return None
    try:
        dt = datetime.strptime(raw.strip(), "%m/%d/%Y %H:%M:%S")
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        return None


def _extract_div_by_id(html_text: str, element_id: str) -> str | None:
    """基于标签深度匹配提取指定 id 的 <div> 内部 HTML（零依赖可靠处理嵌套 div）。"""
    open_match = re.search(rf'<div\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', html_text, re.I)
    if not open_match:
        return None
    start = open_match.end()
    depth = 1
    for m in re.finditer(r"<(/?)div\b[^>]*>", html_text[start:], re.I):
        if m.group(1) == "/":
            depth -= 1
            if depth == 0:
                return html_text[start : start + m.start()]
        else:
            depth += 1
    return None


def extract_pros_and_criticism(content: str) -> tuple[str | None, str | None]:
    """从学生长评中提取简短的亮点（pros）与吐槽（criticism）摘要句。"""
    sentences = [s.strip() for s in re.split(r"[。！？!?；;\n]+", content) if len(s.strip()) >= 6]
    pros: str | None = None
    criticism: str | None = None
    for s in sentences:
        if pros is None and any(k in s for k in PROS_HINTS):
            pros = s[:120]
        if criticism is None and any(k in s for k in CRITICISM_HINTS):
            criticism = s[:120]
        if pros and criticism:
            break
    return pros, criticism


def parse_search_results(
    html_text: str,
    *,
    known_codes: set[str] | None = None,
) -> list[dict[str, Any]]:
    """解析 icourse.club 搜索结果页 HTML，返回候选课程-教师条目列表。"""
    parts = SEARCH_ITEM_SPLIT_RE.split(html_text)
    if len(parts) <= 1:
        return []

    results: list[dict[str, Any]] = []
    for block in parts[1:]:
        # 截断到分页导航或页脚前，避免把页脚内容混入最后一条
        block = block.split("<nav>", 1)[0]
        link_m = COURSE_LINK_RE.search(block)
        if not link_m:
            continue

        page_id = int(link_m.group("id"))
        course_name, instructors = split_title_course_and_instructors(link_m.group("title"))
        if not instructors:
            continue

        code_m = DATA_COURSE_CODE_RE.search(block)
        raw_code = code_m.group("code").strip() if code_m else None
        course_code = normalize_course_code(raw_code, known_codes)

        score: float | None = None
        review_count = 0
        sc_m = SCORE_AND_COUNT_RE.search(block)
        if sc_m:
            score = round(float(sc_m.group("score")), 2)
            review_count = int(sc_m.group("count"))

        wl_m = TAG_WORKLOAD_RE.search(block)
        gr_m = TAG_GRADING_RE.search(block)
        workload_tag = normalize_tag(wl_m.group("val") if wl_m else None)
        grading_tag = normalize_tag(gr_m.group("val") if gr_m else None)

        results.append(
            {
                "course_code": course_code,
                "course_name": course_name or None,
                "instructors": instructors,
                "icourse_page_id": page_id,
                "icourse_url": COURSE_URL_TMPL.format(page_id=page_id),
                "icourse_score": score,
                "review_count": review_count,
                "workload_tag": workload_tag,
                "grading_tag": grading_tag,
                "summary_text": None,
                "student_comments": [],
            }
        )
    return results


def parse_course_detail(
    html_text: str,
    *,
    page_id: int | None = None,
    known_codes: set[str] | None = None,
    max_comments: int = 5,
    max_summary_chars: int = 500,
    max_comment_chars: int = 600,
) -> dict[str, Any]:
    """解析 icourse.club 单个课程详情页 HTML，提取评分、标签、AI 总结与精选短评。"""
    course_name: str | None = None
    instructors: list[str] = []

    h3_m = TITLE_H3_RE.search(html_text)
    if h3_m:
        course_name = strip_html_text(h3_m.group("name")) or None
        teacher_raw = strip_html_text(h3_m.group("teacher")).strip("（）() ")
        if teacher_raw:
            instructors = [t.strip() for t in re.split(r"[、,，/;&]+|\s+", teacher_raw) if t.strip()]

    code_m = DATA_COURSE_CODE_RE.search(html_text) or COURSE_CODE_TEXT_RE.search(html_text)
    course_code = normalize_course_code(code_m.group("code") if code_m else None, known_codes)

    score: float | None = None
    review_count = 0
    sc_m = SCORE_AND_COUNT_RE.search(html_text)
    if sc_m:
        score = round(float(sc_m.group("score")), 2)
        review_count = int(sc_m.group("count"))

    header_slice = html_text.split("<!-- 点评开始 -->", 1)[0]
    wl_m = TAG_WORKLOAD_RE.search(header_slice)
    gr_m = TAG_GRADING_RE.search(header_slice)
    workload_tag = normalize_tag(wl_m.group("val") if wl_m else None)
    grading_tag = normalize_tag(gr_m.group("val") if gr_m else None)

    # 优先取社区 AI 总结，其次取课程简介
    summary_raw = _extract_div_by_id(html_text, "course-summary") or _extract_div_by_id(html_text, "course-intro")
    summary_text: str | None = None
    if summary_raw:
        text = re.sub(r"\s+", " ", strip_html_text(summary_raw)).strip()
        if text:
            summary_text = text[:max_summary_chars] + ("…" if len(text) > max_summary_chars else "")

    comments: list[dict[str, Any]] = []
    if max_comments > 0:
        matches = list(REVIEW_BLOCK_SPLIT_RE.finditer(html_text))
        for idx, m in enumerate(matches):
            if len(comments) >= max_comments:
                break
            post_id = m.group("post_id")
            end_pos = matches[idx + 1].start() if idx + 1 < len(matches) else len(html_text)
            chunk = html_text[m.end() : end_pos]

            content_html = _extract_div_by_id(chunk, f"review-content-{post_id}")
            content = re.sub(r"\s+", " ", strip_html_text(content_html or "")).strip()
            if not content:
                continue
            if len(content) > max_comment_chars:
                content = content[:max_comment_chars] + "…"

            # 统计评价星级（5 星制映射到 0..10 分）
            head_before_content = chunk.split(f'id="review-content-{post_id}"', 1)[0]
            full_stars = len(re.findall(r'glyphicon-star(?![-\w])', head_before_content))
            half_stars = len(re.findall(r'glyphicon-star-half', head_before_content))
            rating: float | None = None
            if full_stars > 0 or half_stars > 0:
                rating = min(10.0, float(full_stars * 2 + half_stars))

            sem_m = REVIEW_SEMESTER_RE.search(head_before_content)
            semester = sem_m.group("sem").strip() if sem_m else None

            likes_m = re.search(rf'id="review-upvote-count-{re.escape(post_id)}"[^>]*>\s*(\d+)\s*<', chunk)
            likes = int(likes_m.group(1)) if likes_m else 0

            after_content = chunk.split(f'id="review-content-{post_id}"', 1)[-1]
            dt_m = LOCALTIME_RE.search(after_content)
            posted_at = parse_icourse_datetime(dt_m.group("dt")) if dt_m else None

            pros, criticism = extract_pros_and_criticism(content)
            comments.append(
                {
                    "review_post_id": f"icourse-{post_id}",
                    "semester": semester,
                    "rating": rating,
                    "pros": pros,
                    "criticism": criticism,
                    "content": content,
                    "likes": likes,
                    "posted_at": posted_at,
                }
            )

    return {
        "course_code": course_code,
        "course_name": course_name,
        "instructors": instructors,
        "icourse_page_id": page_id,
        "icourse_url": COURSE_URL_TMPL.format(page_id=page_id) if page_id is not None else None,
        "icourse_score": score,
        "review_count": review_count,
        "workload_tag": workload_tag,
        "grading_tag": grading_tag,
        "summary_text": summary_text,
        "student_comments": comments,
    }


def build_review_snapshot(
    entries: list[dict[str, Any]],
    *,
    source_id: str = "icourse-2026-fall",
    title: str = "USTC 评课社区（icourse.club）真实口碑快照",
    url: str = f"{ICOURSE_BASE_URL}/",
    notes: str | None = None,
) -> dict[str, Any]:
    """将解析后的课程评课条目展开为按 (course_code, instructor_name) 去重的 Model 2B 快照。"""
    by_pair: dict[tuple[str, str], dict[str, Any]] = {}

    for item in entries:
        code = (item.get("course_code") or "").strip()
        if not code:
            continue
        instructors = item.get("instructors") or (
            [item["instructor_name"]] if item.get("instructor_name") else []
        )
        for teacher in instructors:
            teacher = str(teacher).strip()
            if not teacher:
                continue
            record = {
                "course_code": code,
                "course_name": item.get("course_name") or None,
                "instructor_name": teacher,
                "icourse_page_id": item.get("icourse_page_id"),
                "icourse_url": item.get("icourse_url"),
                "icourse_score": item.get("icourse_score"),
                "review_count": int(item.get("review_count") or 0),
                "workload_tag": item.get("workload_tag"),
                "grading_tag": item.get("grading_tag"),
                "summary_text": item.get("summary_text"),
                "student_comments": list(item.get("student_comments") or []),
            }
            key = (code, teacher)
            prev = by_pair.get(key)
            if prev is None or _prefer_new_record(prev, record):
                by_pair[key] = record

    reviews = sorted(by_pair.values(), key=lambda r: (r["course_code"], r["instructor_name"]))
    snapshot: dict[str, Any] = {
        "schema_version": "1.0",
        "source": {
            "source_id": source_id,
            "title": title,
            "url": url,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "notes": notes or f"自动抓取自 icourse.club，共收集 {len(reviews)} 条（课程号 × 教师）评课记录",
        },
        "reviews": reviews,
    }
    validate_review_snapshot(snapshot)
    return snapshot


def _prefer_new_record(prev: dict[str, Any], new: dict[str, Any]) -> bool:
    """同一 (course_code, instructor_name) 冲突时优先保留评价数更多、详情更完整的条目。"""
    prev_rank = (prev["review_count"], bool(prev.get("summary_text")), len(prev.get("student_comments") or []))
    new_rank = (new["review_count"], bool(new.get("summary_text")), len(new.get("student_comments") or []))
    return new_rank > prev_rank


def fetch_html(
    url: str,
    *,
    timeout: float = 20.0,
    retries: int = 3,
    retry_backoff: float = 1.5,
) -> str:
    """带指数退避重试的 HTTP GET 请求。"""
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib_request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; ustc-course-planner/1.0)",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                },
            )
            with urllib_request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt + 1 < retries:
                time.sleep(retry_backoff * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def load_targets_from_catalog(
    catalog_path: Path,
    *,
    department: str | None = None,
    education_level: str | None = None,
    course_codes: list[str] | None = None,
    limit: int = 30,
) -> tuple[list[tuple[str, set[str]]], set[str]]:
    """从 Model 2A 教务快照抽取待抓取的 (course_code, 教师集合) 目标列表。"""
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    code_filter = set(course_codes) if course_codes else None

    teachers_by_code: dict[str, set[str]] = {}
    all_codes: set[str] = set()
    for sec in data.get("sections") or []:
        code = str(sec.get("course_code") or "").strip()
        if not code:
            continue
        all_codes.add(code)
        if code_filter and code not in code_filter:
            continue
        if department and sec.get("department") != department:
            continue
        if education_level and sec.get("education_level") != education_level:
            continue
        tset = teachers_by_code.setdefault(code, set())
        for t in sec.get("instructors") or []:
            if t and str(t).strip():
                tset.add(str(t).strip())

    # 优先抓取班次/教师数较多的热门课程，提升实测匹配率
    ordered = sorted(teachers_by_code.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    if limit > 0:
        ordered = ordered[:limit]
    return ordered, all_codes


def crawl_icourse_reviews(
    targets: list[tuple[str, set[str]]],
    *,
    known_codes: set[str] | None = None,
    delay: float = 0.5,
    skip_details: bool = False,
    max_comments: int = 5,
    max_pages_per_course: int = 5,
    match_catalog_teachers_only: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """按目标课程号逐个查询 icourse.club 并可选抓取详情页。"""
    collected: list[dict[str, Any]] = []
    stats = {"queried_courses": 0, "matched_pages": 0, "detail_fetched": 0, "errors": 0}
    seen_page_ids: set[int] = set()

    for idx, (query_code, expected_teachers) in enumerate(targets, start=1):
        stats["queried_courses"] += 1
        search_url = SEARCH_URL_TMPL.format(query=urllib_parse.quote(query_code), page=1)
        try:
            search_html = fetch_html(search_url)
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            print(f"[WARN] ({idx}/{len(targets)}) 搜索 {query_code} 失败: {exc}", file=sys.stderr, flush=True)
            continue

        items = parse_search_results(search_html, known_codes=known_codes)
        matched_this_course = 0
        for item in items:
            if max_pages_per_course > 0 and matched_this_course >= max_pages_per_course:
                break
            item_code = item.get("course_code")
            # 若按课程号检索，只保留对应课程号的评课页，避免模糊搜索串课
            if query_code and re.fullmatch(r"[A-Za-z0-9._-]+", query_code):
                if item_code and item_code != query_code:
                    continue
                if not item_code:
                    item["course_code"] = query_code

            if match_catalog_teachers_only and expected_teachers:
                if not (set(item["instructors"]) & expected_teachers):
                    continue

            page_id = item["icourse_page_id"]
            if page_id in seen_page_ids:
                continue
            seen_page_ids.add(page_id)
            stats["matched_pages"] += 1
            matched_this_course += 1

            if not skip_details and item["review_count"] > 0:
                if delay > 0:
                    time.sleep(delay)
                try:
                    detail_html = fetch_html(item["icourse_url"])
                    detail = parse_course_detail(
                        detail_html,
                        page_id=page_id,
                        known_codes=known_codes,
                        max_comments=max_comments,
                    )
                    # 用搜索页字段补全详情页可能缺失的值
                    if not detail.get("course_code"):
                        detail["course_code"] = item["course_code"]
                    if not detail.get("course_name"):
                        detail["course_name"] = item["course_name"]
                    if not detail.get("instructors"):
                        detail["instructors"] = item["instructors"]
                    if detail.get("icourse_score") is None:
                        detail["icourse_score"] = item["icourse_score"]
                    if detail.get("review_count", 0) == 0:
                        detail["review_count"] = item["review_count"]
                    if not detail.get("workload_tag"):
                        detail["workload_tag"] = item["workload_tag"]
                    if not detail.get("grading_tag"):
                        detail["grading_tag"] = item["grading_tag"]
                    collected.append(detail)
                    stats["detail_fetched"] += 1
                except Exception as exc:  # noqa: BLE001
                    stats["errors"] += 1
                    print(
                        f"[WARN] 抓取详情页 /course/{page_id}/ 失败，降级使用搜索摘要: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
                    collected.append(item)
            else:
                collected.append(item)

        print(
            f"  [{idx}/{len(targets)}] {query_code}: 匹配 {matched_this_course} 个评课页（累计 {len(collected)} 条）",
            flush=True,
        )
        if delay > 0 and idx < len(targets):
            time.sleep(delay)

    return collected, stats


def main() -> int:
    parser = argparse.ArgumentParser(
        description="抓取中科大评课社区（icourse.club）真实评课数据并输出 Model 2B JSON / 导入 PostgreSQL"
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=None,
        help="Model 2A 开课快照 JSON 路径（如 data/catalog-2026-fall.json）",
    )
    parser.add_argument(
        "--course-codes",
        default=None,
        help="逗号分隔的课程号列表（如 COMP6108P,COMP6001P,DSCI6002P）",
    )
    parser.add_argument(
        "--query",
        default=None,
        help="直接按关键词搜索评课社区（如 高级数据库系统）",
    )
    parser.add_argument("--department", default=None, help="结合 --catalog 时仅抓取指定开课单位的课程")
    parser.add_argument("--education-level", default=None, help="结合 --catalog 时按 undergrad/grad 过滤")
    parser.add_argument("--limit", type=int, default=30, help="最多检索多少门课程（0 表示不限，默认 30）")
    parser.add_argument("--delay", type=float, default=0.5, help="请求间隔秒数（礼貌限速，默认 0.5s）")
    parser.add_argument("--max-comments", type=int, default=5, help="每门课最多保留多少条高赞短评（默认 5）")
    parser.add_argument(
        "--max-pages-per-course",
        type=int,
        default=5,
        help="每门课程最多抓取多少个教师评课页（0 表示不限，默认 5）",
    )
    parser.add_argument("--skip-details", action="store_true", help="仅抓搜索列表评分与标签，跳过详情页抓取")
    parser.add_argument(
        "--match-catalog-teachers-only",
        action="store_true",
        help="仅保留在开课快照中实际任教该课程的教师评课记录",
    )
    parser.add_argument("--source-id", default="icourse-2026-fall", help="Model 2B source.source_id 标识")
    parser.add_argument(
        "--out",
        type=Path,
        default=PROJECT_ROOT / "data" / "reviews-2026-fall.json",
        help="输出 Model 2B JSON 文件路径",
    )
    parser.add_argument("--import-db", action="store_true", help="抓取并校验通过后直接导入本地 PostgreSQL")
    args = parser.parse_args()

    explicit_codes = [c.strip() for c in args.course_codes.split(",") if c.strip()] if args.course_codes else None
    targets: list[tuple[str, set[str]]] = []
    known_codes: set[str] | None = None

    if args.catalog is not None:
        if not args.catalog.is_file():
            print(f"[FAIL] 未找到开课快照文件: {args.catalog}", file=sys.stderr)
            return 1
        targets, known_codes = load_targets_from_catalog(
            args.catalog,
            department=args.department,
            education_level=args.education_level,
            course_codes=explicit_codes,
            limit=args.limit,
        )
    elif explicit_codes:
        targets = [(code, set()) for code in explicit_codes]
        known_codes = set(explicit_codes)
    elif args.query:
        targets = [(args.query.strip(), set())]
    else:
        default_catalog = PROJECT_ROOT / "data" / "catalog-2026-fall.json"
        if default_catalog.is_file():
            targets, known_codes = load_targets_from_catalog(
                default_catalog,
                department=args.department,
                education_level=args.education_level,
                limit=args.limit,
            )
        else:
            parser.error("请提供 --catalog、--course-codes 或 --query 参数之一")

    print(f"开始抓取 icourse.club 评课数据：目标检索 {len(targets)} 项（skip_details={args.skip_details}）...", flush=True)
    entries, stats = crawl_icourse_reviews(
        targets,
        known_codes=known_codes,
        delay=args.delay,
        skip_details=args.skip_details,
        max_comments=args.max_comments,
        max_pages_per_course=args.max_pages_per_course,
        match_catalog_teachers_only=args.match_catalog_teachers_only,
    )

    notes = (
        f"自动抓取自 icourse.club，检索课程 {stats['queried_courses']} 门，"
        f"匹配评课页 {stats['matched_pages']} 个，抓取详情页 {stats['detail_fetched']} 个"
    )
    snapshot = build_review_snapshot(entries, source_id=args.source_id, notes=notes)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    total_comments = sum(len(r["student_comments"]) for r in snapshot["reviews"])
    print(f"[OK] 已保存校验通过的 Model 2B 评课快照到 {args.out}")
    print(
        f"     评课条目={len(snapshot['reviews'])}，精选短评={total_comments}，"
        f"详情页={stats['detail_fetched']}，异常={stats['errors']}"
    )

    if args.import_db:
        conn = connect_db()
        try:
            count = import_review_snapshot(conn, snapshot)
            print(f"[OK] 已导入 PostgreSQL course_reviews: {count} 条")
        finally:
            conn.close()
    else:
        print(f"提示：可执行 `flask --app app import-reviews {args.out}` 导入本地 PostgreSQL。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
