"""在独立、自动回滚的 schema 内复测 2026 秋季开课查询，不重置业务库。"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
import sys
from uuid import uuid4

from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db import MIGRATIONS_DIR, connect_db, run_sql_file
from app.services.catalog_review_validator import validate_catalog_snapshot
from app.services.importers import import_catalog_snapshot

SEMESTER = "2026-Fall"
# 2026-12-14 的清洗结果，见 docs/query-plans.txt。
BASELINE_COUNT = 2882
BASELINE_SHA256 = "489283e82b78191bac1202453af87804fc3be7d5e1c7641a08d80c99dc3b9bed"
PREPARE_SQL = Path(__file__).with_name("explain_bench.sql").read_text(encoding="utf-8").split("-- psql only")[0]


def check_snapshot(data, mode="current"):
    validate_catalog_snapshot(data)
    rows = data["sections"]
    if data["source"].get("url") != "https://catalog.ustc.edu.cn/api/teach/lesson/list-for-teach/461":
        raise ValueError("请使用教务系统 461 学期的快照")
    if data["semester"]["code"] != SEMESTER or data["semester"].get("ustc_semester_id") != 461:
        raise ValueError("需要 2026-Fall（461）快照")
    ids = [row.get("ustc_lesson_id") for row in rows]
    if not ids or any(type(value) is not int or value <= 0 for value in ids):
        raise ValueError("快照不能为空，每个班次都需要正整数教务 ID")
    if len(set(ids)) != len(ids):
        raise ValueError("教务 ID 重复")
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if mode == "baseline" and (len(rows) != BASELINE_COUNT or digest != BASELINE_SHA256):
        raise ValueError(
            f"历史基准要求 2026-12-14 的 {BASELINE_COUNT} 个班次及相同摘要，"
            f"当前 {len(rows)} 个班次、摘要 {digest}。复测其他快照请用 --mode current"
        )
    return digest


def measure(conn, statement, runs):
    explain = sql.SQL("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ") + statement
    # 预热两次，并使用中位耗时对应的实测计划，保留全套执行时间。
    for _ in range(2):
        conn.execute(explain).fetchone()
    plans = [conn.execute(explain).fetchone()["QUERY PLAN"][0] for _ in range(runs)]
    times = [p["Execution Time"] for p in plans]
    representative = min(plans, key=lambda p: abs(p["Execution Time"] - median(times)))
    return {"median_ms": median(times), "samples_ms": times, "explain": representative}


def _run_benchmark(conn, data, runs, *, mode, digest):
    schema = sql.Identifier("bench_" + uuid4().hex)
    result = {
        "mode": mode, "source": data["source"]["url"], "fetched_at": data["source"]["fetched_at"],
        "sections_sha256": digest, "postgres": conn.info.parameter_status("server_version"),
        "runs": runs, "queries": {}, "index_bytes": {},
    }
    queries = result["queries"]
    # 保存点回滚时，驱动的自动预编译缓存可能同时清除手动 PREPARE。
    conn.prepare_threshold = None
    with conn.transaction(force_rollback=True):
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(schema))
        conn.execute("SET LOCAL plan_cache_mode = force_custom_plan")
        run_sql_file(conn, MIGRATIONS_DIR / "001_initial.sql")
        result["imported"] = import_catalog_snapshot(conn, data)
        conn.execute("ANALYZE courses, sections, section_meetings")
        conn.execute(PREPARE_SQL)

        course_rows = None
        for name in ("courses_before", "courses_after"):
            stmt = sql.SQL("EXECUTE {} ({})").format(sql.Identifier(name), SEMESTER)
            rows = conn.execute(stmt).fetchall()
            if course_rows is not None and course_rows != rows:
                raise RuntimeError("课程查询改写改变了结果或顺序")
            course_rows = rows
            queries[name] = measure(conn, stmt, runs)

        ids = [r["section_id"] for r in conn.execute(
            "SELECT section_id FROM sections WHERE semester = %s ORDER BY course_code, section_no, section_id",
            (SEMESTER,),
        )]
        if len(ids) != len(data["sections"]):
            raise RuntimeError("导入后的班次数量与快照不符")
        sizes = [n for n in (1, 31, 201) if n < len(ids)] + [len(ids)]
        baseline = {}
        for stage in ("before", "wide", "after"):
            # 每个候选索引在独立保存点中创建和撤销，互不影响。
            with conn.transaction(force_rollback=True):
                if stage == "wide":
                    conn.execute("""
                        CREATE INDEX bench_wide ON section_meetings
                        (section_id, weekday, start_period, meeting_id)
                    """)
                elif stage == "after":
                    run_sql_file(conn, MIGRATIONS_DIR / "003_indexes.sql")
                result["index_bytes"][stage] = conn.execute("""
                    SELECT coalesce(sum(pg_relation_size(indexrelid)), 0)::bigint AS bytes
                    FROM pg_index WHERE indrelid = 'section_meetings'::regclass AND NOT indisprimary
                """).fetchone()["bytes"]
                for size in sizes:
                    stmt = sql.SQL("EXECUTE meetings ({})").format(ids[:size])
                    rows = conn.execute(stmt).fetchall()
                    if stage == "before":
                        baseline[size] = rows
                    elif baseline[size] != rows:
                        raise RuntimeError(f"索引改变了 {size} 个班次的时段结果或顺序")
                    queries[f"meetings_{size}_{stage}"] = measure(conn, stmt, runs)
        for name in ("courses_before", "courses_after", "meetings"):
            conn.execute(sql.SQL("DEALLOCATE {}").format(sql.Identifier(name)))
    return result


def print_summary(report):
    """只打印计划结构及计数，避免展示整组班次 ID。"""
    def show_node(node, indent="  "):
        label = node.get("Index Name") or node.get("Relation Name") or ""
        print(f"{indent}{node['Node Type']} {label} rows={node['Actual Rows']} "
              f"hit={node['Shared Hit Blocks']} read={node['Shared Read Blocks']}")
        for child in node.get("Plans", []):
            show_node(child, indent + "  ")

    for key in ("mode", "source", "fetched_at", "sections_sha256", "postgres", "imported", "runs", "index_bytes"):
        print(key, report[key])
    for name, item in report["queries"].items():
        print(f"\n{name} median_ms={item['median_ms']:.3f} samples_ms={item['samples_ms']}")
        show_node(item["explain"]["Plan"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--mode", choices=("current", "baseline"), default="current",
                        help="current 按输入快照复测（默认），baseline 严格匹配 2026-12-14 历史快照")
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "query-plans.json")
    args = parser.parse_args()
    if args.runs < 3 or args.out.resolve() == args.snapshot.resolve():
        parser.error("至少运行三次，输出文件不能覆盖输入快照")
    data = json.loads(args.snapshot.read_bytes())
    try:
        digest = check_snapshot(data, args.mode)
    except ValueError as exc:
        parser.error(str(exc))
    with connect_db() as conn:
        report = _run_benchmark(conn, data, args.runs, mode=args.mode, digest=digest)
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print_summary(report)
    print(f"结果与顺序一致，完整计划见 {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
