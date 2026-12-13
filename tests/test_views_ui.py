"""HTML 页面路由、模板渲染、学分进度面板与 JSON 导出下载测试。"""

from __future__ import annotations

import json

import psycopg
import pytest

from app import create_app, views
from app.db import connect_db, get_database_url, run_migrations
from app.services.demo_seed import seed_demo_plan
from app.services.student_profile_validator import validate_student_profile


def test_setup_hint_renders_503_when_pg_unavailable(monkeypatch):
    def _fail_db():
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(views, "get_db", _fail_db)
    client = create_app({"TESTING": True}).test_client()

    resp = client.get("/")
    assert resp.status_code == 503
    assert "init-db --reset --seed" in resp.get_data(as_text=True)


def test_setup_hint_shows_one_click_init_when_tables_missing(monkeypatch):
    monkeypatch.setattr(views, "get_db", lambda: object())

    def _missing_table(_conn):
        raise psycopg.errors.UndefinedTable('relation "shared_plans" does not exist')

    monkeypatch.setattr(views.plan_repo, "get_default_plan_id", _missing_table)
    client = create_app({"TESTING": True}).test_client()

    resp = client.get("/")
    assert resp.status_code == 200
    assert "一键建表并导入演示数据" in resp.get_data(as_text=True)


@pytest.fixture()
def ui_pg_client():
    dsn = get_database_url()
    try:
        conn = connect_db(dsn)
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL 尚未启动: {exc}")
    run_migrations(conn, reset=True)
    seed_demo_plan(conn)
    conn.close()
    return create_app({"TESTING": True, "DATABASE_URL": dsn}).test_client()


def test_plan_detail_page_renders_timetable_audit_reviews_and_json_download(ui_pg_client):
    # 1. 首页重定向至 demo-plan
    root_resp = ui_pg_client.get("/")
    assert root_resp.status_code == 302
    assert "/plans/demo-plan" in root_resp.headers["Location"]

    # 2. 主页面渲染候选池、评课、个人优先按钮、学分进度与自定占位
    resp = ui_pg_client.get("/plans/demo-plan?course=X")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "X02" in html
    assert "9.1" in html
    assert "加入课表" in html
    assert "标为已修" in html
    assert "添加好友" in html
    assert "学分进度" in html
    assert "已选" in html
    assert "实验室组会" in html
    assert "ustc/grad/0854/085410-ai-saids-2025" in html
    assert "导出 JSON" in html

    # 3. 下载成员 A 的 StudentProfile JSON 并通过 Model 3 校验
    dl = ui_pg_client.get("/plans/demo-plan/members/A/download")
    assert dl.status_code == 200
    assert "attachment" in dl.headers["Content-Disposition"]
    exported = json.loads(dl.get_data(as_text=True))
    validate_student_profile(exported)


def test_interactive_personal_first_apis(ui_pg_client):
    # 1. 一键加入/退选单个班次
    r_add = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/locks/toggle",
        json={"section_id": "X02"},
    )
    assert r_add.status_code == 200
    body_add = r_add.get_json()
    assert body_add["ok"] is True
    assert body_add["locked"] is True
    assert "X02" in body_add["locked_section_ids"]

    r_rm = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/locks/toggle",
        json={"section_id": "X02"},
    )
    assert r_rm.status_code == 200
    body_rm = r_rm.get_json()
    assert body_rm["ok"] is True
    assert body_rm["locked"] is False
    assert "X02" not in body_rm["locked_section_ids"]

    # 2. 一键标记/取消已修课程
    r_comp_on = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/completed/toggle",
        json={"course_code": "X", "course_name": "算法设计与分析", "credits": 3.0},
    )
    assert r_comp_on.status_code == 200
    assert r_comp_on.get_json()["completed"] is True

    r_comp_off = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/completed/toggle",
        json={"course_code": "X"},
    )
    assert r_comp_off.status_code == 200
    assert r_comp_off.get_json()["completed"] is False

    # 3. 切换培养方案模板
    r_tpl = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/template",
        json={"rule_template_id": "ustc/grad/0854/085411-bigdata-2025"},
    )
    assert r_tpl.status_code == 200
    assert r_tpl.get_json()["rule_template_id"] == "ustc/grad/0854/085411-bigdata-2025"

    # 4. 添加与删除个人自定义占位时段
    r_slot = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/busy-slots",
        json={"label": "助教答疑", "weekday": 4, "start_period": 8, "end_period": 9, "hard": True},
    )
    assert r_slot.status_code == 200
    slot_id = r_slot.get_json()["slot"]["slot_id"]

    r_slot_del = ui_pg_client.delete(f"/api/plans/demo-plan/members/A/busy-slots/{slot_id}")
    assert r_slot_del.status_code == 200
    assert r_slot_del.get_json()["deleted_slot_id"] == slot_id

    # 5. 添加与移除协作好友（支持暂不绑定培养方案的纯排课模式）
    r_friend = ui_pg_client.post(
        "/api/plans/demo-plan/members",
        json={"nickname": "纯排课好友", "rule_template_id": None},
    )
    assert r_friend.status_code == 200
    new_member_id = r_friend.get_json()["member_id"]
    assert new_member_id not in {"A", "B"}
    assert r_friend.get_json()["rule_template_id"] is None

    r_friend_del = ui_pg_client.delete(f"/api/plans/demo-plan/members/{new_member_id}")
    assert r_friend_del.status_code == 200
    assert r_friend_del.get_json()["removed_member_id"] == new_member_id

    # 6. 个人学分门槛微调与恢复默认
    r_ov = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/rule-overrides",
        json={"rule_overrides": [{"rule_id": "major_core_credits", "min_credits": 10.0}]},
    )
    assert r_ov.status_code == 200
    assert r_ov.get_json()["rule_overrides"] == [{"rule_id": "major_core_credits", "min_credits": 10.0}]

    r_ov_reset = ui_pg_client.post(
        "/api/plans/demo-plan/members/A/rule-overrides",
        json={"rule_overrides": []},
    )
    assert r_ov_reset.status_code == 200
    assert r_ov_reset.get_json()["rule_overrides"] == []
