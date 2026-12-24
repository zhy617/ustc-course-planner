"""演示在独立 schema 中运行，退出和异常都应清理，不影响调用方数据。"""

import psycopg
import pytest

from app import create_app
from app.db import connect_db, get_database_url
from scripts import defense_demo as demo


@pytest.fixture
def dsn():
    try:
        with connect_db():
            return get_database_url()
    except psycopg.OperationalError:
        pytest.skip("需要 PostgreSQL 演示库")


def test_demo_replays_and_restores_initial_state(dsn, capsys):
    with demo.demo_database(dsn) as scoped:
        with connect_db(scoped) as conn:
            schema = conn.execute("SELECT current_schema() AS name").fetchone()["name"]
            assert schema.startswith("defense_")
        demo.demonstrate(scoped)
        output = capsys.readouterr().out
        assert "pg_blocking_pids" in output and "23503" in output
        client = create_app({"TESTING": True, "DATABASE_URL": scoped}).test_client()
        assert client.get("/plans/demo-plan?course=X&member=A").status_code == 200
        assert "MATH301-01" in client.get("/plans/demo-plan?member=B&course=MATH301").text
        assert client.get("/api/plans/demo-plan/members/B/export").json["schedule"]["locked_section_ids"] == []
        assert client.get("/api/plans/demo-plan/candidates?course=X").json["counts"]["available"] == 1
    with connect_db(dsn) as conn:
        assert conn.execute("SELECT to_regnamespace(%s) AS n", (schema,)).fetchone()["n"] is None


def test_demo_cleans_up_when_seed_fails(dsn, monkeypatch):
    seen = []

    def fail(conn):
        seen.append(conn.execute("SELECT current_schema() AS name").fetchone()["name"])
        raise RuntimeError("模拟初始化失败")

    monkeypatch.setattr(demo, "seed_demo_plan", fail)
    with pytest.raises(RuntimeError, match="模拟初始化失败"):
        with demo.demo_database(dsn):
            pytest.fail("不应启动工作台")
    with connect_db(dsn) as conn:
        assert conn.execute("SELECT to_regnamespace(%s) AS n", (seen[0],)).fetchone()["n"] is None


def test_show_plans_uses_actual_sample_sizes(capsys):
    report = {
        "imported": {"sections": 7}, "runs": 3, "postgres": "19", "fetched_at": "2026-12-23",
        "sections_sha256": "test", "index_bytes": {"before": 0, "wide": 8192, "after": 4096},
        "queries": {
            f"meetings_{size}_{stage}": {"samples_ms": [1, 3, 2], "median_ms": 2}
            for size in (1, 7) for stage in ("before", "wide", "after")
        },
    }
    demo.show_plans(report)
    output = capsys.readouterr().out
    assert "7 班次" in output and output.count("2.000") == 6
    report["queries"]["meetings_7_before"]["median_ms"] = 0
    with pytest.raises(ValueError, match="中位数"):
        demo.show_plans(report)
