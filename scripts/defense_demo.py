"""在随机 schema 演示共同候选、计划锁和外键回滚。可另启本地工作台。"""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
from statistics import median
import sys
from time import monotonic, sleep
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import create_app
from app.db import connect_db, run_migrations
from app.repositories import plan_repo
from app.services.candidate_service import list_candidates
from app.services.demo_seed import seed_demo_plan
from app.services.plan_service import update_member_locks

PLAN = "demo-plan"
MEMBER = "B"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


@contextmanager
def demo_database(dsn):
    """只在本次创建的 schema 里运行迁移和种子，不使用 public 作为回退。"""
    name = "defense_" + uuid4().hex
    schema = sql.Identifier(name)
    scoped = make_conninfo(dsn, options=f"-csearch_path={name} -cstatement_timeout=15000")
    with connect_db(dsn) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            with connect_db(scoped) as conn:
                path = conn.execute("SELECT current_schemas(false) AS path").fetchone()["path"]
                require(path == [name], "无法确认演示库隔离，停止初始化")
                run_migrations(conn)
                seed_demo_plan(conn)
            yield scoped
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def available(conn):
    return [c["section_id"] for c in list_candidates(conn, PLAN, "X") if c["status"] == "available"]


def locked(conn):
    return [r["section_id"] for r in plan_repo.list_member_locked_sections(conn, PLAN, member_id=MEMBER)]


def wait_for_block(observer, writer, waiter, future):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        blockers = observer.execute(
            "SELECT pg_blocking_pids(%s) AS pids", (waiter.info.backend_pid,)
        ).fetchone()["pids"]
        if writer.info.backend_pid in blockers:
            return blockers
        if future.done():
            future.result()
            raise RuntimeError("第二个写者没有等待计划锁")
        sleep(0.025)
    raise RuntimeError("8 秒内未观察到预期的阻塞关系")


def demonstrate(dsn):
    with connect_db(dsn) as observer, connect_db(dsn) as first, connect_db(dsn) as second:
        isolation = first.execute("SHOW transaction_isolation").fetchone()["transaction_isolation"]
        print("PostgreSQL", first.info.parameter_status("server_version"), "·", isolation.upper())
        chain = [available(observer)]
        for ids in (["MATH301-01"], []):
            update_member_locks(first, PLAN, MEMBER, ids)
            chain.append(available(observer))
        require(chain == [["X02"], [], ["X02"]], f"共同候选异常 {chain}")
        print("① 乙加入、移除实变函数，X 的共同候选", chain)

        update_member_locks(first, PLAN, MEMBER, ["SEM101-W8"])
        require(not available(observer), "第 8 周应与 X02 冲突")
        with ThreadPoolExecutor(max_workers=1) as pool:
            with first.transaction():
                # 服务内层保存点释放后，行锁仍由外层事务持有。
                update_member_locks(first, PLAN, MEMBER, ["SEM101-W9"])
                committed_time = plan_repo.get_plan(first, PLAN)["updated_at"]
                pending = pool.submit(
                    update_member_locks, second, PLAN, MEMBER, ["MATH301-01", "NON_EXISTENT_999"]
                )
                blockers = wait_for_block(observer, first, second, pending)
                print(f"② T1 写入第 9 周，尚未提交。pg_blocking_pids({second.info.backend_pid}) = {blockers}")
                visible = locked(observer)
                require(visible == ["SEM101-W8"], f"第三个连接意外读到 {visible}")
                print("③ 独立连接看到原课表", visible)
            try:
                pending.result(timeout=16)
            except psycopg.errors.ForeignKeyViolation as exc:
                print("④ T1 已提交，T2 的第二个班次违反外键，整组回滚。SQLSTATE", exc.sqlstate)
            else:
                raise RuntimeError("无效班次没有触发预期的外键错误")

        final, common = locked(observer), available(observer)
        require(final == ["SEM101-W9"] and common == ["X02"], "回滚后锁课或候选不一致")
        require(plan_repo.get_plan(observer, PLAN)["updated_at"] == committed_time, "失败事务改变了计划时间")
        print("⑤ 回滚后乙仍锁定", final, "共同候选", common, "计划更新时间不变")
        update_member_locks(first, PLAN, MEMBER, [])
        require(locked(observer) == [] and available(observer) == ["X02"], "演示状态恢复失败")


def serve(dsn, port):
    app = create_app({"DATABASE_URL": dsn})
    with make_server("127.0.0.1", port, app) as server:
        base = f"http://127.0.0.1:{server.server_port}/plans/{PLAN}"
        print("甲", base + "?course=X&member=A")
        print("乙", base + "?member=B&course=MATH301")
        print("按 Ctrl+C 退出并移除本次演示 schema。", flush=True)
        server.serve_forever()


def show_plans(report):
    """按实际规模展示同一份 benchmark_queries 报告，不跨批次比较。"""
    count = report["imported"]["sections"]
    runs = report["runs"]
    if type(count) is not int or count < 1 or type(runs) is not int or runs < 3:
        raise ValueError("报告的班次数或采样次数无效")
    stages = ("before", "wide", "after")
    lines = []
    for size in sorted({1, 31, 201, count}):
        if size > count:
            continue
        times = []
        for stage in stages:
            item = report["queries"][f"meetings_{size}_{stage}"]
            samples = item["samples_ms"]
            if not isinstance(samples, list) or len(samples) != runs or any(
                type(t) not in (int, float) or not math.isfinite(t) or t < 0 for t in samples
            ):
                raise ValueError(f"{size} 个班次的 {stage} 采样不完整")
            value = median(samples)
            if value != item["median_ms"]:
                raise ValueError("报告中位数与原始采样不符")
            times.append(f"{value:.3f}")
        lines.append(f"{size:>6}    " + "    ".join(times))
    sizes = [report["index_bytes"][key] / 1024 for key in stages]
    print(f"PostgreSQL {report['postgres']} · {report['fetched_at']} · {count} 班次 · {runs} 次中位数")
    print("快照摘要", report["sections_sha256"])
    print("班次数    原始     四列     单列   （SQL 执行时间，ms）")
    print("\n".join(lines))
    print("新增索引大小（KiB）", *sizes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plans", type=Path, help="离线展示 benchmark_queries.py 输出的 JSON")
    mode.add_argument("--serve", action="store_true", help="实验结束后打开本地演示服务")
    parser.add_argument("--port", type=int, default=5050)
    args = parser.parse_args()
    if args.plans:
        try:
            show_plans(json.loads(args.plans.read_bytes()))
        except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
            parser.error(f"无法读取查询基准报告：{exc}")
        return
    dsn = os.environ.get("DEFENSE_DATABASE_URL")
    if not dsn:
        parser.error("请用 DEFENSE_DATABASE_URL 显式指定专用 PostgreSQL 演示库")
    if not 1 <= args.port <= 65535:
        parser.error("端口应在 1 到 65535 之间")
    os.environ["DEEPSEEK_API_KEY"] = " "
    with demo_database(dsn) as scoped:
        demonstrate(scoped)
        if args.serve:
            serve(scoped, args.port)


if __name__ == "__main__":
    main()
