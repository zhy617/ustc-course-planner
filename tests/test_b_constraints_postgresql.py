"""B's migration contract and SQL counterexamples in disposable schemas.

Set DATABASE_URL to a dedicated test database. Existing project integration
tests rebuild public; these B tests create and remove only random schemas.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import uuid

import psycopg
from psycopg import sql
import pytest

from app.db import connect_db, get_database_url, run_migrations

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "db/migrations"


@pytest.fixture
def b_conn():
    try:
        conn = connect_db(get_database_url())
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL unavailable; set DATABASE_URL to run B database checks")
    schema = "b_test_" + uuid.uuid4().hex
    try:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        yield conn
    finally:
        if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            conn.rollback()
        conn.execute("SET search_path TO public")
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        conn.close()


def test_schedule_version_upgrade_preserves_existing_locks(b_conn, tmp_path):
    for name in ("001_initial.sql", "002_constraints.sql", "003_indexes.sql"):
        shutil.copy2(MIGRATIONS / name, tmp_path / name)
    run_migrations(b_conn, migrations_dir=tmp_path)
    b_conn.execute("""
        INSERT INTO courses(course_code, course_name, credits) VALUES ('X', 'Old course', 1);
        INSERT INTO sections(section_id, course_code, semester, section_no)
            VALUES ('X01', 'X', '2026-Fall', '01');
        INSERT INTO shared_plans(plan_id, title, semester) VALUES ('p', 'Old plan', '2026-Fall');
        INSERT INTO plan_members(plan_id, member_id, nickname, degree_level)
            VALUES ('p', 'A', 'A', 'master_prof'), ('p', 'B', 'B', 'master_prof');
        INSERT INTO member_locked_sections(plan_id, member_id, section_id) VALUES ('p', 'A', 'X01');
    """)
    assert run_migrations(b_conn) == ["004_schedule_version.sql"]
    versions = b_conn.execute("SELECT schedule_version FROM plan_members ORDER BY member_id").fetchall()
    assert len({row["schedule_version"] for row in versions}) == 2
    assert run_migrations(b_conn) == []
    assert b_conn.execute("SELECT schedule_version FROM plan_members ORDER BY member_id").fetchall() == versions
    assert b_conn.execute("SELECT member_id, section_id FROM member_locked_sections").fetchall() == [
        {"member_id": "A", "section_id": "X01"}
    ]


def test_constraint_sql_and_repeat_migration(b_conn):
    assert run_migrations(b_conn) == ["001_initial.sql", "002_constraints.sql", "003_indexes.sql", "004_schedule_version.sql"]
    assert run_migrations(b_conn) == []
    b_conn.execute((ROOT / "tests/sql/test_constraints.sql").read_text(encoding="utf-8"))
    assert b_conn.execute("SELECT count(*) AS n FROM courses").fetchone()["n"] == 0


def test_later_migration_failure_rolls_back_entire_batch(b_conn, tmp_path):
    for name in ("001_initial.sql", "002_constraints.sql"):
        shutil.copy2(MIGRATIONS / name, tmp_path / name)
    (tmp_path / "003_failure.sql").write_text("SELECT 1/0;", encoding="utf-8")
    with pytest.raises(psycopg.errors.DivisionByZero):
        run_migrations(b_conn, migrations_dir=tmp_path)
    assert b_conn.execute("SELECT to_regclass('courses') AS value").fetchone()["value"] is None
    assert b_conn.execute("SELECT to_regclass('schema_migrations') AS value").fetchone()["value"] is None
    assert b_conn.execute("SELECT to_regprocedure('valid_schedule_weeks(smallint[],int4range)') AS value").fetchone()["value"] is None


@pytest.mark.parametrize(
    "actual, expected, accepted",
    [
        ("23503", "23503|23001", True),
        ("23001", "23503|23001", True),
        ("23505", "23503|23001", False),
        (None, "23503|23001", False),
        ("23001", "23503", False),
        ("23503", "23503", True),
    ],
    ids=["old-restrict", "new-restrict", "wrong-error", "unexpected-success", "strict-child-fk", "child-fk"],
)
def test_sql_counterexample_checker_rejects_false_positives(b_conn, actual, expected, accepted):
    """Exercise the shipped SQL helper, including newer-server error codes on PG 17."""
    script = (ROOT / "tests/sql/test_constraints.sql").read_text(encoding="utf-8")
    helper = script.split("CREATE FUNCTION pg_temp.expect_error", 1)[1].split("$$;", 1)[0]
    with b_conn.transaction():
        b_conn.execute("CREATE FUNCTION pg_temp.expect_error" + helper + "$$;")
        statement = "SELECT 1" if actual is None else (
            "DO $probe$ BEGIN RAISE EXCEPTION 'injected probe' USING ERRCODE = '"
            + actual + "'; END $probe$;"
        )
        if accepted:
            b_conn.execute("SELECT pg_temp.expect_error(%s, %s, %s)", ("probe", statement, expected))
        else:
            message = "unexpectedly accepted" if actual is None else "wanted .* got"
            with pytest.raises(psycopg.errors.RaiseException, match=message):
                with b_conn.transaction():
                    b_conn.execute("SELECT pg_temp.expect_error(%s, %s, %s)", ("probe", statement, expected))


@pytest.mark.parametrize("kind", ["week", "semester", "eligibility"])
def test_dirty_upgrade_is_atomic_and_retryable(b_conn, tmp_path, kind):
    shutil.copy2(MIGRATIONS / "001_initial.sql", tmp_path / "001_initial.sql")
    run_migrations(b_conn, migrations_dir=tmp_path)
    b_conn.execute("""
        INSERT INTO courses(course_code,course_name,credits) VALUES ('X','X',2),('Y','Y',2);
        INSERT INTO sections(section_id,semester,course_code,section_no)
        VALUES ('X01','2026-Fall','X','01');
        INSERT INTO shared_plans(plan_id,title,semester) VALUES ('P','plan','2026-Fall');
        INSERT INTO plan_members(plan_id,member_id,nickname,degree_level)
        VALUES ('P','A','A','undergrad');
        INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('P','A','X01');
        INSERT INTO rule_templates(template_id,degree_level,title,cohort_years)
        VALUES ('T','undergrad','T',ARRAY[2026]);
    """)
    if kind == "week":
        b_conn.execute("""INSERT INTO section_meetings(section_id,weekday,start_period,end_period,week_range,weeks)
                        VALUES ('X01',1,1,2,'[1,2)',ARRAY[0]::smallint[])""")
        expected = psycopg.errors.CheckViolation
        repair = "UPDATE section_meetings SET weeks=ARRAY[1]::smallint[]"
    elif kind == "semester":
        b_conn.execute("UPDATE sections SET semester='2027-Spring'")
        expected = psycopg.errors.ForeignKeyViolation
        repair = "UPDATE sections SET semester='2026-Fall'"
    else:
        b_conn.execute("""INSERT INTO eligibility_rules(template_id,course_code,section_id,eligibility_status)
                        VALUES ('T','Y','X01','allowed')""")
        expected = psycopg.errors.ForeignKeyViolation
        repair = "UPDATE eligibility_rules SET course_code='X'"
    with pytest.raises(expected):
        run_migrations(b_conn)
    assert b_conn.execute("SELECT filename FROM schema_migrations ORDER BY filename").fetchall() == [{"filename": "001_initial.sql"}]
    assert b_conn.execute("SELECT count(*) AS n FROM member_locked_sections").fetchone()["n"] == 1
    assert b_conn.execute("""SELECT count(*) AS n FROM information_schema.columns
        WHERE table_schema=current_schema() AND table_name='member_locked_sections' AND column_name='semester'""").fetchone()["n"] == 0
    b_conn.execute(repair)
    assert run_migrations(b_conn) == ["002_constraints.sql", "003_indexes.sql", "004_schedule_version.sql"]
    assert b_conn.execute("SELECT semester FROM member_locked_sections").fetchone()["semester"] == "2026-Fall"


def test_standalone_verifier_including_concurrent_fk_lock(b_conn):
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/verify_b_constraints.py")],
        env={**os.environ, "DATABASE_URL": get_database_url()},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS concurrent parent update waits on FK lock" in result.stdout
    assert "ALL B CONSTRAINT CHECKS PASSED" in result.stdout
