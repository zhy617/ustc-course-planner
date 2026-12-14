"""Run B's SQL checks in random disposable schemas. No production data changes.

Usage: set DATABASE_URL, then python scripts/verify_b_constraints.py
Dependency: psycopg[binary]>=3.2,<4. Missing DB is a failure, never a silent skip.
"""
import os
from pathlib import Path
import uuid
import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
DDL = (ROOT / 'db/migrations/001_initial.sql').read_text(encoding='utf-8')
MIGRATION = (ROOT / 'db/migrations/002_constraints.sql').read_text(encoding='utf-8')
TEST = (ROOT / 'tests/sql/test_constraints.sql').read_text(encoding='utf-8')

def main():
    dsn = os.environ.get('DATABASE_URL')
    if not dsn:
        raise SystemExit('Set DATABASE_URL to a disposable PostgreSQL database first.')
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        conn.add_notice_handler(lambda diag: print(diag.message_primary))
        print('PostgreSQL', conn.info.server_version)
        for legacy in (False, True):
            schema = 'b_verify_' + uuid.uuid4().hex
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            try:
                conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
                conn.execute(DDL)
                if legacy:
                    conn.execute("INSERT INTO courses(course_code,course_name,credits) VALUES ('OLD','old',1)")
                    conn.execute("INSERT INTO sections(section_id,semester,course_code,section_no) VALUES ('OLD','2026-Fall','OLD','1')")
                    conn.execute("INSERT INTO section_meetings(section_id,weekday,start_period,end_period,week_range,weeks) VALUES ('OLD',1,1,1,'[1,2)',ARRAY[0]::smallint[])")
                    conn.execute("INSERT INTO shared_plans(plan_id,title,semester) VALUES ('OLD','old','2026-Fall')")
                    conn.execute("INSERT INTO plan_members(plan_id,member_id,nickname,degree_level) VALUES ('OLD','A','old','undergrad')")
                    conn.execute("INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('OLD','A','OLD')")
                    try:
                        with conn.transaction():
                            conn.execute(MIGRATION)
                    except psycopg.errors.CheckViolation:
                        pass
                    else:
                        raise AssertionError('dirty legacy data unexpectedly migrated')
                    assert conn.execute("SELECT count(*) FROM schema_migrations WHERE filename='002_constraints.sql'").fetchone()[0] == 0
                    assert conn.execute("SELECT to_regprocedure('valid_schedule_weeks(smallint[],int4range)')").fetchone()[0] is None
                    assert conn.execute('SELECT weeks FROM section_meetings').fetchone()[0] == [0]
                    conn.execute("UPDATE section_meetings SET weeks=ARRAY[1]::smallint[]")
                with conn.transaction():
                    conn.execute(MIGRATION)
                assert conn.execute("SELECT count(*) FROM schema_migrations WHERE filename='002_constraints.sql'").fetchone()[0] == 1
                if legacy:
                    assert conn.execute("SELECT semester FROM member_locked_sections WHERE plan_id='OLD'").fetchone()[0] == '2026-Fall'
                    # A concurrent parent change cannot bypass an uncommitted lock.
                    with psycopg.connect(dsn, autocommit=True) as other:
                        other.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
                        other.execute("SET lock_timeout = '250ms'")
                        conn.execute('BEGIN')
                        conn.execute("INSERT INTO plan_members(plan_id,member_id,nickname,degree_level) VALUES ('OLD','B','other','undergrad')")
                        conn.execute("INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('OLD','B','OLD')")
                        try:
                            other.execute("UPDATE sections SET semester='2027-Spring' WHERE section_id='OLD'")
                        except psycopg.errors.LockNotAvailable:
                            print('PASS concurrent parent update waits on FK lock')
                        else:
                            raise AssertionError('concurrent parent update did not wait')
                        finally:
                            conn.execute('ROLLBACK')
                conn.execute(TEST)
                print('PASS', 'legacy rejection / repair / upgrade' if legacy else 'empty database migration')
            finally:
                if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    conn.execute('ROLLBACK')
                conn.execute('SET search_path TO public')
                conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
    print('ALL B CONSTRAINT CHECKS PASSED')

if __name__ == '__main__':
    main()
