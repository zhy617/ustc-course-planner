"""新架构后端端到端 PostgreSQL 集成测试（覆盖 6 项核心验收、Model 1-5 闭环与事务回滚）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from copy import deepcopy
from html import unescape
import json
import re
from urllib.parse import parse_qs, urlsplit

import psycopg
import pytest

from app import create_app
from app.db import connect_db, get_database_url, run_migrations
from app.repositories import plan_repo
from app.services.candidate_service import list_candidates, summarize_candidate_groups
from app.services.demo_seed import seed_demo_plan
from app.services.importers import export_student_profile, import_student_profile
from app.services.plan_service import toggle_member_lock, update_member_locks
from app.services.student_profile_validator import validate_student_profile


@pytest.fixture(scope="module")
def _verify_pg_reachable():
    dsn = get_database_url()
    try:
        conn = connect_db(dsn)
        conn.close()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL 尚未启动 ({dsn}): {exc}")


@pytest.fixture()
def pg_conn(_verify_pg_reachable):
    conn = connect_db(get_database_url())
    run_migrations(conn, reset=True)
    seed_demo_plan(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def client(pg_conn):
    app = create_app({"TESTING": True, "DATABASE_URL": get_database_url()})
    return app.test_client()


def test_case_1_same_section_different_credit_impacts_and_reviews(pg_conn):
    """用例 1：只有 X02 可同修；甲乙在不同专业规则下展示不同学分归属且附带评课社区口碑。"""
    cands = {c["section_id"]: c for c in list_candidates(pg_conn, "demo-plan", course_code="X")}
    assert cands["X01"]["status"] == "blocked"
    assert cands["X02"]["status"] == "available"
    assert cands["X02"]["review"]["icourse_score"] == 9.1

    m_x02 = {m["member_id"]: m for m in cands["X02"]["members"]}
    assert "专业选修" in m_x02["A"]["credit_module_display"]
    assert "跨领域" in m_x02["B"]["credit_module_display"] or "外专业" in m_x02["B"]["credit_module_display"]

    # 真实跨专业课程 COMP6108P：甲为外专业认证选修（需导师签字），乙为计算机技术专业基础课
    db_cands = {c["section_id"]: c for c in list_candidates(pg_conn, "demo-plan", course_code="COMP6108P")}
    assert db_cands["COMP6108P.01"]["status"] == "available"
    m_db = {m["member_id"]: m for m in db_cands["COMP6108P.01"]["members"]}
    assert m_db["A"]["credit_impact"]["approval_required"] is True
    assert "domain_foundation" in m_db["B"]["credit_impact"]["matched_pools"]


def test_case_2_divergence_each_has_section_no_common_candidate(pg_conn):
    """用例 2：乙锁定周二同期 MATH301-01 后，甲可选 X02、乙可选 X01，共同候选为空并触发诊断提示。"""
    update_member_locks(pg_conn, "demo-plan", "B", ["MATH301-01"])
    members = plan_repo.list_plan_members(pg_conn, "demo-plan")
    cands = list_candidates(pg_conn, "demo-plan", course_code="X", members=members)
    summary = summarize_candidate_groups(cands, members)

    assert summary["counts"]["available"] == 0
    assert summary["counts"]["pending"] == 0
    indiv = {x["member_id"]: x["section_ids"] for x in summary["individual_options"]}
    assert indiv["A"] == ["X02"]
    assert indiv["B"] == ["X01"]
    assert summary["divergence_notice"] is not None


def test_case_3_week_boundary_8_vs_9(pg_conn):
    """用例 3：周次边界——乙仅第 9 周周二有课 X02 仍可选；换成第 8 周后冲突。"""
    update_member_locks(pg_conn, "demo-plan", "B", ["SEM101-W9"])
    c9 = {c["section_id"]: c for c in list_candidates(pg_conn, "demo-plan", course_code="X")}
    assert c9["X02"]["status"] == "available"

    update_member_locks(pg_conn, "demo-plan", "B", ["SEM101-W8"])
    c8 = {c["section_id"]: c for c in list_candidates(pg_conn, "demo-plan", course_code="X")}
    assert c8["X02"]["status"] == "blocked"
    b_entry = next(m for m in c8["X02"]["members"] if m["member_id"] == "B")
    assert b_entry["conflicts"][0]["overlap_weeks"] == [8]


def test_case_4_missing_eligibility_moves_to_pending_keeping_credit_info(pg_conn):
    """用例 4：缺少乙对 Y 的报名依据 -> Y01 进入 pending，且学分归类仍正常显示。"""
    cands = {c["section_id"]: c for c in list_candidates(pg_conn, "demo-plan", course_code="Y")}
    assert cands["Y01"]["status"] == "pending"
    b_entry = next(m for m in cands["Y01"]["members"] if m["member_id"] == "B")
    assert b_entry["eligibility"] == "unknown"
    assert b_entry["credit_module"] is not None


def test_case_5_and_6_api_persistence_and_mid_tx_fk_rollback(client):
    """用例 5 & 6：接口持久化跨实例重启一致 + 半途外键失败自动回滚。"""
    version = client.get("/api/plans/demo-plan/members/B/locks").json["schedule_version"]
    resp = client.post("/api/plans/demo-plan/locks", json={
        "member_id": "B", "section_ids": ["SEM101-W9"], "expected_version": version,
    })
    assert resp.status_code == 200

    # 新建 Flask 实例模拟重启读取
    restarted = create_app({"TESTING": True, "DATABASE_URL": get_database_url()}).test_client()
    r1 = restarted.get("/api/plans/demo-plan/candidates?course=X").get_json()
    assert r1["counts"]["available"] == 1

    # 半途外键失败：包含合法 MATH301-01 + 非法 NON_EXISTENT -> 400 且 rolled_back=True
    fail_resp = restarted.post(
        "/api/plans/demo-plan/locks",
        json={"member_id": "B", "section_ids": ["MATH301-01", "NON_EXISTENT_999"],
              "expected_version": resp.json["schedule_version"]},
    )
    assert fail_resp.status_code == 400
    assert fail_resp.get_json()["rolled_back"] is True

    # 原锁定课 SEM101-W9 完好保留，X02 仍为 available
    r2 = restarted.get("/api/plans/demo-plan/candidates?course=X").get_json()
    assert r2["counts"]["available"] == 1


def test_model3_export_import_roundtrip_and_atomic_rollback(client, pg_conn):
    """验证 Model 3 便携式档案导出校验、好友导入及含非法班次时的事务回滚。"""
    exp_resp = client.get("/api/plans/demo-plan/members/A/export")
    assert exp_resp.status_code == 200
    exported = exp_resp.get_json()
    validate_student_profile(exported)
    assert exported["academic_rules"]["rule_template_id"] == "ustc/grad/0854/085410-ai-saids-2025"

    # 修改导出档案并导入到成员 B（验证跨成员共享 JSON）
    cloned_for_b = deepcopy(exported)
    cloned_for_b["profile"]["member_key"] = "B"
    cloned_for_b["profile"]["nickname"] = "乙（从好友JSON导入）"
    cloned_for_b["schedule"]["locked_section_ids"] = ["SEM101-W9"]
    version = client.get("/api/plans/demo-plan/members/B/locks").json["schedule_version"]
    imp_resp = client.post("/api/plans/demo-plan/members/B/import", json=cloned_for_b,
                           headers={"X-Schedule-Version": str(version)})
    assert imp_resp.status_code == 200
    assert imp_resp.get_json()["locked_sections"] == 1

    # 传入含非法 section_id 的档案 -> 事务 T2 回滚，乙的昵称与锁课均保持导入前状态
    bad_profile = deepcopy(cloned_for_b)
    bad_profile["profile"]["nickname"] = "不应落库的昵称"
    bad_profile["schedule"]["locked_section_ids"] = ["SEM101-W9", "GHOST_SECTION_404"]
    bad_resp = client.post("/api/plans/demo-plan/members/B/import", json=bad_profile,
                           headers={"X-Schedule-Version": str(imp_resp.json["schedule_version"])})
    assert bad_resp.status_code == 400
    assert bad_resp.get_json()["rolled_back"] is True

    after_b = export_student_profile(pg_conn, "demo-plan", "B")
    assert after_b["profile"]["nickname"] == "乙（从好友JSON导入）"
    assert after_b["schedule"]["locked_section_ids"] == ["SEM101-W9"]


def test_stale_schedule_rejected_across_all_http_writers(client):
    base = "/api/plans/demo-plan"
    member = base + "/members/B"
    url = member + "/locks"
    old = client.get(url)
    assert old.cache_control.no_store
    version = old.json["schedule_version"]
    assert old.json["locked_section_ids"] == []
    profile = client.get(member + "/export").json
    new = client.post(url + "/toggle", json={"expected_version": version, "section_id": "MATH301-01"})
    assert new.status_code == 200
    saved = client.get(url).json
    assert saved["locked_section_ids"] == ["MATH301-01"]
    assert saved["schedule_version"] == new.json["schedule_version"] > version
    stale = {"member_id": "B", "section_ids": [], "expected_version": version}
    assert client.post(base + "/locks", json=stale).status_code == 409
    assert client.post("/plans/demo-plan/locks", data=stale).status_code == 409
    assert client.post(url + "/toggle", json={
        "expected_version": version, "section_id": "MATH301-01",
    }).status_code == 409
    assert client.post(member + "/import", json=profile,
                       headers={"X-Schedule-Version": str(version)}).status_code == 409
    assert client.get(url).json == saved
    cleared = client.post(base + "/locks", json={**stale, "expected_version": saved["schedule_version"]})
    assert cleared.status_code == 200
    assert cleared.json["schedule_version"] > saved["schedule_version"]
    assert client.get(url).json["locked_section_ids"] == []


def test_missing_or_malformed_schedule_preconditions(client):
    base = "/api/plans/demo-plan"
    url = base + "/members/A"
    old = client.get(url + "/locks").json
    body = {"member_id": "A", "section_ids": []}
    assert client.post(base + "/locks", json=body).status_code == 428
    assert client.post("/plans/demo-plan/locks", data=body).status_code == 428
    assert client.post(url + "/locks/toggle", json={"section_id": "X02"}).status_code == 428
    assert client.post(url + "/import", json=client.get(url + "/export").json).status_code == 428
    for bad in [False, True, "", "1", 0, -1, 1.0, 2**53, [], {}]:
        assert client.post(base + "/locks", json={**body, "expected_version": bad}).status_code == 400
    assert client.get(url + "/locks").json == old
    assert client.get(base + "/members/UNKNOWN/locks").status_code == 404


def test_schedule_versions_are_member_scoped_and_rollback_safe(client):
    base = "/api/plans/demo-plan"
    a = base + "/members/A/locks"
    b = base + "/members/B/locks"
    old_a, old_b = client.get(a).json, client.get(b).json
    body = {"member_id": "B", "expected_version": old_b["schedule_version"]}
    failed = client.post(base + "/locks", json={**body, "section_ids": ["X02", "INVALID"]})
    assert failed.status_code == 400 and failed.json["rolled_back"]
    assert client.get(b).json == old_b
    saved = client.post(base + "/locks", json={**body, "section_ids": ["X02"]})
    assert saved.status_code == 200
    assert client.get(a).json == old_a
    noop = client.post(b + "/toggle", json={
        "expected_version": saved.json["schedule_version"], "section_id": "X02", "action": "add",
    })
    assert noop.json["schedule_version"] == saved.json["schedule_version"]
    form = client.post("/plans/demo-plan/locks", data={
        "member_id": "A", "expected_version": old_a["schedule_version"], "section_ids": "X02",
    })
    assert form.status_code == 302 and client.get(a).json["locked_section_ids"] == ["X02"]


def test_import_and_member_recreation_invalidate_old_versions(client):
    path = "/api/plans/demo-plan/members/B"
    profile = client.get(path + "/export").json
    start = client.get(path + "/locks").json["schedule_version"]
    res = client.post(path + "/import", json=profile, headers={"X-Schedule-Version": str(start)})
    assert res.status_code == 200 and res.json["schedule_version"] > start
    current = res.json["schedule_version"]
    bad = deepcopy(profile)
    bad["schedule"]["locked_section_ids"] = ["NON_EXISTENT"]
    res = client.post(path + "/import", json=bad, headers={"X-Schedule-Version": str(current)})
    assert res.status_code == 400 and client.get(path + "/locks").json["schedule_version"] == current
    assert client.delete(path).status_code == 200
    assert client.post(path + "/import", json=profile,
                       headers={"X-Schedule-Version": str(current)}).status_code == 409
    created = client.post(path + "/import", json=profile)
    assert created.status_code == 200 and created.json["schedule_version"] > current
    assert client.post(path + "/locks/toggle", json={
        "section_id": "X02", "expected_version": current,
    }).status_code == 409


def test_waiting_writer_rechecks_version_after_plan_lock(pg_conn):
    from app.services.schedule_version import ScheduleVersionError

    plan, member = "demo-plan", "B"
    before = plan_repo.get_member_schedule(pg_conn, plan, member)
    with connect_db() as first, connect_db() as second, ThreadPoolExecutor(max_workers=1) as pool:
        second.execute("SET statement_timeout = '15s'")
        with first.transaction():
            saved = update_member_locks(first, plan, member, ["SEM101-W9"],
                                        expected_version=before["schedule_version"])
            pending = pool.submit(update_member_locks, second, plan, member, ["MATH301-01"],
                                  expected_version=before["schedule_version"])
            deadline = monotonic() + 8
            while first.info.backend_pid not in pg_conn.execute(
                "SELECT pg_blocking_pids(%s) AS pids", (second.info.backend_pid,)
            ).fetchone()["pids"]:
                assert not pending.done() and monotonic() < deadline
                sleep(0.02)
        with pytest.raises(ScheduleVersionError) as error:
            pending.result(timeout=15)
        assert error.value.status == 409
        assert plan_repo.get_member_schedule(pg_conn, plan, member) == saved


def test_model5_ai_advice_grounding_and_nl_rule_parser_endpoints(client):
    """验证 Model 5B 防幻觉顾问接口与 Model 5A 自然语言规则解析接口。"""
    adv_resp = client.post(
        "/api/plans/demo-plan/ai-advice",
        json={"question": "推荐最适合一起选的班次", "course": "X"},
    )
    assert adv_resp.status_code == 200
    adv = adv_resp.get_json()
    assert adv["response"]["ok"] is True
    assert adv["response"]["grounding_checked"] is True
    assert adv["response"]["recommendations"][0]["section_id"] == "X02"

    parse_resp = client.post(
        "/api/ai/parse-rules",
        json={
            "raw_text": "我是人工智能与数据科学学院的，数学课必须选一门。必修课必须选大于等于8学分。选修+必修必须大于等于23学分。还能选择其他专业的选修和必修课认证自己的选修课，但是最多两门。还有素质课，素质课只能最多认证3学分。",
            "base_rule_template_id": "ustc/grad/0854/085410-ai-2025",
        },
    )
    assert parse_resp.status_code == 200
    parsed = parse_resp.get_json()
    assert parsed["response"]["requires_user_confirmation"] is True
    ov_map = {o["id"]: o for o in parsed["response"]["proposed_rule_overrides"]}
    assert ov_map["math-min-one"]["min"] == 1
    assert ov_map["foundation-min"]["min"] == 8.0
    assert ov_map["pro-combined-min"]["min"] == 23.0
    assert ov_map["cross-major-transfer"]["max"] == 2
    assert ov_map["quality-cap"]["max"] == 3.0


def test_audits_and_rules_endpoints(client):
    rules_resp = client.get("/api/rules")
    assert rules_resp.status_code == 200
    tpl_ids = {t["template_id"] for t in rules_resp.get_json()["templates"]}
    assert "ustc/grad/0854/085410-ai-saids-2025" in tpl_ids
    assert "ustc/grad/0854/085404-cs-2025" in tpl_ids

    audits_resp = client.get("/api/plans/demo-plan/audits")
    assert audits_resp.status_code == 200
    audits = audits_resp.get_json()["audits"]
    assert audits["A"]["rule_template_id"] == "ustc/grad/0854/085410-ai-saids-2025"
    assert audits["B"]["rule_template_id"] == "ustc/grad/0854/085404-cs-2025"


@pytest.mark.parametrize("invalid_replacement", [False, True], ids=["commit", "fk-rollback"])
def test_concurrent_plan_locks(pg_conn, invalid_replacement):
    """第二个写者须在计划行等待；外键失败须保留前一写者已提交的班次。"""
    plan, member = "demo-plan", "B"
    update_member_locks(pg_conn, plan, member, ["SEM101-W8"])

    def locked_sections():
        return sorted(row["section_id"] for row in plan_repo.list_member_locked_sections(
            pg_conn, plan, member_id=member
        ))

    with connect_db() as first, connect_db() as second, ThreadPoolExecutor(max_workers=1) as pool:
        second.execute("SET statement_timeout = '15s'")
        with first.transaction():
            update_member_locks(first, plan, member, ["SEM101-W9"])
            committed_at = plan_repo.get_plan(first, plan)["updated_at"]
            if invalid_replacement:
                pending = pool.submit(update_member_locks, second, plan, member,
                                      ["MATH301-01", "NON_EXISTENT_999"])
            else:
                pending = pool.submit(toggle_member_lock, second, plan, member, "X01", "add")

            # 观察连接以 autocommit 轮询，让每次检查都能看到最新的阻塞关系。
            deadline = monotonic() + 8
            while True:
                blockers = pg_conn.execute("SELECT pg_blocking_pids(%s) AS pids",
                                           (second.info.backend_pid,)).fetchone()["pids"]
                if first.info.backend_pid in blockers:
                    break
                if pending.done():
                    pending.result()
                    pytest.fail("第二个写者未等待第一个写者提交")
                if monotonic() >= deadline:
                    pytest.fail("未观察到两个写连接之间的锁等待")
                sleep(0.02)
            assert locked_sections() == ["SEM101-W8"]

        if invalid_replacement:
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                pending.result(timeout=15)
            assert locked_sections() == ["SEM101-W9"]
            assert plan_repo.get_plan(pg_conn, plan)["updated_at"] == committed_at
            candidates = list_candidates(pg_conn, plan, course_code="X")
            assert next(c for c in candidates if c["section_id"] == "X02")["status"] == "available"
        else:
            assert sorted(pending.result(timeout=15)["locked_section_ids"]) == ["SEM101-W9", "X01"]
            assert locked_sections() == ["SEM101-W9", "X01"]


def test_catalog_queries_match_benchmark_and_keep_sections_distinct(pg_conn):
    from app.repositories import catalog_repo
    from scripts.benchmark_queries import PREPARE_SQL

    assert run_migrations(pg_conn) == []
    assert pg_conn.execute(
        "SELECT to_regclass('idx_section_meetings_section_id') AS idx"
    ).fetchone()["idx"]
    pg_conn.execute(PREPARE_SQL)
    before = pg_conn.execute("EXECUTE courses_before('2026-Fall')").fetchall()
    after = pg_conn.execute("EXECUTE courses_after('2026-Fall')").fetchall()
    assert before == after == catalog_repo.list_courses_for_semester(pg_conn, "2026-Fall")
    assert [c["course_code"] for c in after].count("X") == 1
    assert catalog_repo.list_courses_for_semester(pg_conn, "no-such-semester") == []

    ids = ["X02", "X01", "no-such-section"]
    by_id = catalog_repo.fetch_meetings_by_section_ids(pg_conn, ids)
    ordered = pg_conn.execute("EXECUTE meetings(ARRAY['X02','X01','no-such-section'])").fetchall()
    assert by_id["no-such-section"] == []
    assert [r["section_id"] for r in ordered] == ["X01", "X02"]
    assert [dict(r, location=r["room"]) for r in ordered] == by_id["X01"] + by_id["X02"]


def test_workbench_reads_each_input_once(pg_conn, monkeypatch):
    from unittest.mock import Mock

    from app.repositories import catalog_repo
    from app.services.plan_service import get_plan_page_data

    expected = list_candidates(pg_conn, "demo-plan", search_query="数据科学导论")
    reads = [
        (catalog_repo, "list_sections_with_meetings"),
        (plan_repo, "get_plan"),
        (plan_repo, "list_member_locked_sections"),
        (plan_repo, "list_member_busy_slots"),
        (plan_repo, "list_member_completed_courses"),
    ]
    for repo, name in reads:
        monkeypatch.setattr(repo, name, Mock(wraps=getattr(repo, name)))
    page = get_plan_page_data(pg_conn, "demo-plan", search_query="数据科学导论")
    assert page["candidates"] == expected
    assert [c["status"] for c in expected] == ["blocked", "available"]
    for repo, name in reads:
        getattr(repo, name).assert_called_once()


def test_workbench_limit_preserves_all_sections_of_one_course(pg_conn):
    from app.services.plan_service import get_plan_page_data

    pg_conn.execute("""
        INSERT INTO sections (section_id, semester, course_code, section_no)
        SELECT 'X' || i, '2026-Fall', 'X', i::text FROM generate_series(10, 20) i
    """)
    all_courses = get_plan_page_data(pg_conn, "demo-plan", selected_course="ALL", limit=10)
    assert all_courses["has_more"] and len(all_courses["candidates"]) == 10
    single = get_plan_page_data(pg_conn, "demo-plan", selected_course="X", limit=10)
    assert not single["has_more"]
    assert len(single["candidates"]) == 13
    assert single["candidates"] == list_candidates(pg_conn, "demo-plan", course_code="X")
    empty = get_plan_page_data(pg_conn, "demo-plan", search_query="no-such-course")
    assert empty["candidates"] == [] and not empty["has_more"]


@pytest.mark.parametrize("course", ["COMP6108P", "ALL"])
def test_member_switch_keeps_course_selection_and_limit(client, course):
    page = client.get("/plans/demo-plan", query_string={"member": "A", "course": course, "limit": 60})
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    cards = re.findall(r'<article[^>]+data-section-id="([^"]+)"', html)
    assert "COMP6108P.01" in cards

    # Follow the rendered member link, including HTML-escaped query parameters.
    href = next(unescape(link) for link in re.findall(r'<a href="([^"]+)"', html)
                if parse_qs(urlsplit(unescape(link)).query).get("member") == ["B"])
    assert parse_qs(urlsplit(href).query)["limit"] == ["60"]
    switched = client.get(href)
    assert switched.status_code == 200
    assert re.findall(r'<article[^>]+data-section-id="([^"]+)"', switched.get_data(as_text=True)) == cards


def test_advisor_scope_and_cloud_opt_out(client, monkeypatch):
    from app.services import ai_advisor_service as advisor

    monkeypatch.setenv("DEEPSEEK_API_KEY", "stub-not-a-real-key")
    monkeypatch.setattr(advisor, "_call_deepseek_json", lambda *a, **kw: pytest.fail("应留在本地"))
    url = "/api/plans/demo-plan/ai-advice"
    assert b'advisor-question' in client.get("/plans/demo-plan").data
    result = client.post(url, json={"q": "数据科学导论", "section_ids": ["X01", "X02", "Z01"],
                                   "local_only": True, "question": "补学分"}).get_json()
    assert result["request"]["allowed_section_ids"] == ["X02"]
    assert result["response"]["mode"] == "local_fallback"
    assert "学分" in result["response"]["markdown_summary"]
    for sid in ["X01", "Z01", "Y01", "FAKE"]:
        response = client.post(url, json={"course": "ALL", "section_ids": [sid]}).get_json()["response"]
        assert not response["recommendations"]
    assert client.post(url, json={"section_ids": "invalid"}).status_code == 400


def test_advisor_handles_invalid_remote_advice_and_timeout(client, monkeypatch):
    from app.services import ai_advisor_service as advisor

    monkeypatch.setenv("DEEPSEEK_API_KEY", "stub-not-a-real-key")
    def ask():
        data = client.post("/api/plans/demo-plan/ai-advice", json={"course": "X"}).get_json()
        assert [r["section_id"] for r in data["response"]["recommendations"]] == ["X02"]
        return data["response"]

    monkeypatch.setattr(advisor, "_call_deepseek_json", lambda *a, **kw:
                        '{"recommendations":[{"section_id":"X02"},{"section_id":"X02"}]}')
    assert ask()["mode"] == "deepseek"
    for sid in ["X01", "FAKE"]:
        monkeypatch.setattr(advisor, "_call_deepseek_json", lambda *a, **kw:
                            '{"recommendations":[{"section_id":"' + sid + '"}]}')
        assert ask()["mode"] == "local_fallback"

    def unavailable(*args, **kwargs):
        raise TimeoutError("private upstream message")

    monkeypatch.setattr(advisor, "_call_deepseek_json", unavailable)
    result = ask()
    assert result["mode"] == "local_fallback" and "private" not in result["error"]


def test_advisor_groups_cover_visible_sections_and_preserve_reasons(client):
    url = "/api/plans/demo-plan/ai-advice"
    result = client.post(url, json={"course": "ALL", "local_only": True}).get_json()
    groups = result["response"]["groups"]
    assert {k: len(v) for k, v in groups.items()} == {"available": 3, "pending": 5, "blocked": 2}
    assert {r["section_id"] for r in groups["available"]} == set(result["request"]["allowed_section_ids"])
    assert len({r["section_id"] for rows in groups.values() for r in rows}) == 10
    blocked = {r["section_id"]: r["reason"] for r in groups["blocked"]}
    assert "CS201-01" in blocked["X01"] and "乙禁报" in blocked["Z01"]
    y = next(r for r in groups["pending"] if r["section_id"] == "Y01")
    assert "乙缺少报名资格依据" in y["reason"] and "专业选修" in y["credit_fit_summary"]
    x = next(r for r in groups["available"] if r["section_id"] == "X02")
    assert x["rating"] == 9.1 and x["credits"] == 3
    assert "甲" in x["credit_fit_summary"] and "乙" in x["credit_fit_summary"]


def test_advisor_pending_schedule_and_eligibility(client, pg_conn, monkeypatch):
    from app.services import ai_advisor_service as advisor

    monkeypatch.setenv("DEEPSEEK_API_KEY", "stub")
    monkeypatch.setattr(advisor, "_call_deepseek_json", lambda *a, **kw: pytest.fail("无确认班次不发请求"))
    pg_conn.execute("DELETE FROM section_meetings WHERE section_id IN ('X02', 'Y01', 'Z01')")
    payload = {"course": "ALL", "section_ids": ["X02", "Y01", "Z01"]}
    response = client.post("/api/plans/demo-plan/ai-advice", json=payload).get_json()["response"]
    assert not response["recommendations"] and not response["groups"]["available"]
    pending = {r["section_id"]: r for r in response["groups"]["pending"]}
    assert set(pending) == {"X02", "Y01"}
    assert all(r["missing_schedule"] and "缺少上课时段" in r["reason"] for r in pending.values())
    assert "乙缺少报名资格依据" in pending["Y01"]["reason"]
    assert response["groups"]["blocked"][0]["section_id"] == "Z01"


def test_missing_schedule_consistent_across_candidates_page_and_advisor(client, pg_conn):
    base = "/api/plans/demo-plan"
    pg_conn.execute("DELETE FROM section_meetings WHERE section_id IN ('X02','Y01','Z01')")
    result = client.get(f"{base}/candidates?course=X").get_json()
    assert result["counts"] == {"available": 0, "pending": 1, "blocked": 1}
    assert result["divergence_notice"] is None
    assert all("X02" not in m["section_ids"] for m in result["individual_options"])
    rows = {s["section_id"]: s for s in client.get(f"{base}/candidates").get_json()["candidates"]}
    assert rows["X02"]["status_display"] == "时段待核实"
    assert all(not m["can_take_individually"] for m in rows["X02"]["members"])
    assert "乙缺少报名资格依据" in rows["Y01"]["status_reason"]
    assert "缺少上课时段" in rows["Y01"]["status_reason"]
    assert "乙禁报" in rows["Z01"]["status_reason"]

    html = client.get("/plans/demo-plan?course=X").get_data(as_text=True)
    card = html.split('data-section-id="X02"')[1].split("</article>")[0]
    assert 'data-joint-ok="0"' in card and 'data-has-schedule="0"' in card
    assert "时段待核实" in card and "共同无冲突" not in card and "资格待核实" not in card
    answer = client.post(f"{base}/ai-advice", json={"course": "ALL", "local_only": True}).json
    for group, items in answer["response"]["groups"].items():
        for item in items:
            row = rows[item["section_id"]]
            assert (group, item["reason"]) == (row["status"], row["status_reason"])


def test_individual_options_exclude_unverified_eligibility(client):
    data = client.get("/api/plans/demo-plan/candidates?course=Y").get_json()
    choices = {m["member_id"]: m["section_ids"] for m in data["individual_options"]}
    assert "Y01" in choices["A"]
    assert "Y01" not in choices["B"]


def test_advisor_new_template_does_not_invent_eligibility(client):
    result = client.post("/api/plans/demo-plan/members/A/template",
                         json={"rule_template_id": "ustc/grad/0701/070100-math-2025"})
    assert result.status_code == 200
    payload = {"course": "ALL", "local_only": True}
    response = client.post("/api/plans/demo-plan/ai-advice", json=payload).get_json()["response"]
    assert response["recommendations"] == []
    assert len(response["groups"]["pending"]) == 8
    assert "待核实" in response["markdown_summary"]


def test_advisor_cloud_cannot_reclassify_or_inject_sections(client, monkeypatch):
    from app.services import ai_advisor_service as advisor

    monkeypatch.setenv("DEEPSEEK_API_KEY", "stub")
    payload = {"course": "ALL", "section_ids": ["X02", "Y01", "Z01"]}
    url = "/api/plans/demo-plan/ai-advice"

    def fabricated(system_prompt, user_prompt, **kwargs):
        assert "section_id=Y01" not in user_prompt and "section_id=Z01" not in user_prompt
        return json.dumps({"recommendations": [{"section_id": "X02", "why_recommended": "推荐 Z01"}],
                           "groups": {"available": [{"section_id": "Z01"}]}, "markdown_summary": "推荐 Z01"})

    monkeypatch.setattr(advisor, "_call_deepseek_json", fabricated)
    result = client.post(url, json=payload).get_json()["response"]
    assert result["mode"] == "deepseek"
    assert "推荐 Z01" not in str(result)
    assert [r["section_id"] for r in result["groups"]["available"]] == ["X02"]
    assert [r["section_id"] for r in result["groups"]["pending"]] == ["Y01"]
    assert [r["section_id"] for r in result["groups"]["blocked"]] == ["Z01"]

    for bad_id in ("Y01", "Z01"):
        monkeypatch.setattr(advisor, "_call_deepseek_json",
                            lambda *a, **kw: json.dumps({"recommendations": [{"section_id": bad_id}]}))
        fallback = client.post(url, json=payload).get_json()["response"]
        assert fallback["mode"] == "local_fallback"
        assert fallback["groups"] == result["groups"]
