-- Run via psql -X -v ON_ERROR_STOP=1 -f tests/sql/test_constraints.sql
-- Requires an empty, disposable database/schema with 001 and 002 applied.
-- All fixture writes roll back. Unexpected success or wrong SQLSTATE fails.
BEGIN;
CREATE FUNCTION pg_temp.expect_error(label text, statement text, expected text)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE actual text;
BEGIN
    BEGIN
        EXECUTE statement;
    EXCEPTION WHEN OTHERS THEN
        GET STACKED DIAGNOSTICS actual = RETURNED_SQLSTATE;
        IF NOT (actual = ANY(string_to_array(expected, '|'))) THEN
            RAISE EXCEPTION '%: wanted %, got %', label, expected, actual;
        END IF;
        RAISE NOTICE 'PASS % [%]', label, actual;
        RETURN;
    END;
    RAISE EXCEPTION '%: invalid write unexpectedly accepted', label;
END;
$$;

INSERT INTO courses(course_code, course_name, credits) VALUES ('B-X','测试课程 X',2),('B-Y','测试课程 Y',3);
INSERT INTO sections(section_id, semester, course_code, section_no) VALUES
('B-X01','2026-Fall','B-X','01'),('B-X02','2026-Fall','B-X','02'),
('B-XNEXT','2027-Spring','B-X','01'),('B-Y01','2026-Fall','B-Y','01');
INSERT INTO shared_plans(plan_id,title,semester) VALUES
('B-P','甲乙计划','2026-Fall'),('B-Q','另一学期','2027-Spring');
INSERT INTO rule_templates(template_id,degree_level,title,cohort_years)
VALUES ('B-T','undergrad','测试方案',ARRAY[2026]);
INSERT INTO plan_members(plan_id,member_id,nickname,degree_level,rule_template_id) VALUES
('B-P','A','甲','undergrad','B-T'),('B-P','B','乙','undergrad','B-T'),('B-Q','A','甲','undergrad','B-T');
INSERT INTO section_meetings(section_id,weekday,start_period,end_period,week_range,weeks)
VALUES ('B-X01',1,1,2,'[1,9)',ARRAY[1,2,3,4,5,6,7,8]::smallint[]),
('B-X02',2,1,2,'[1,9)',ARRAY[1,3,5,8]::smallint[]);
INSERT INTO member_busy_slots(plan_id,member_id,label,weekday,start_period,end_period,week_range,weeks)
VALUES ('B-P','A','第九周',2,1,2,'[9,10)',ARRAY[9]::smallint[]);
INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('B-P','A','B-X01');
-- Valid upper/lower endpoints, unsorted sparse weeks and historical course.
INSERT INTO member_busy_slots(plan_id,member_id,label,weekday,start_period,end_period,week_range,weeks)
VALUES ('B-P','B','合法边界',7,13,13,'[1,31)',ARRAY[30,1]::smallint[]);
INSERT INTO member_completed_courses(plan_id,member_id,course_code,credits) VALUES ('B-P','A','HISTORY-ONLY',2);
INSERT INTO eligibility_rules(template_id,course_code,section_id,eligibility_status) VALUES
('B-T','B-X',NULL,'unknown'),('B-T','B-X','B-X02','allowed');

SELECT pg_temp.expect_error('week zero', $$UPDATE section_meetings SET weeks=ARRAY[0]::smallint[]$$, '23514');
SELECT pg_temp.expect_error('week 31', $$UPDATE section_meetings SET weeks=ARRAY[31]::smallint[]$$, '23514');
SELECT pg_temp.expect_error('negative week', $$UPDATE section_meetings SET weeks=ARRAY[-1]::smallint[]$$, '23514');
SELECT pg_temp.expect_error('empty weeks', $$UPDATE section_meetings SET weeks='{}'::smallint[]$$, '23514');
SELECT pg_temp.expect_error('null element', $$UPDATE section_meetings SET weeks=ARRAY[1,NULL]::smallint[]$$, '23514');
SELECT pg_temp.expect_error('duplicate weeks', $$UPDATE section_meetings SET weeks=ARRAY[1,1]::smallint[]$$, '23514');
SELECT pg_temp.expect_error('multidimensional weeks', $$UPDATE section_meetings SET weeks=ARRAY[[1,2],[3,4]]::smallint[]$$, '23514');
SELECT pg_temp.expect_error('zero-based array', $$UPDATE section_meetings SET weeks='[0:1]={1,8}'::smallint[]$$, '23514');
SELECT pg_temp.expect_error('wrong envelope', $$UPDATE section_meetings SET week_range='[1,10)'$$, '23514');
SELECT pg_temp.expect_error('unbounded range', $$UPDATE section_meetings SET week_range='(,)'$$, '23514');
SELECT pg_temp.expect_error('empty range', $$UPDATE section_meetings SET week_range='empty'$$, '23514');
SELECT pg_temp.expect_error('busy invalid weeks', $$UPDATE member_busy_slots SET weeks=ARRAY[0]::smallint[]$$, '23514');
SELECT pg_temp.expect_error('weekday invalid', $$UPDATE section_meetings SET weekday=8$$, '23514');
SELECT pg_temp.expect_error('period reversed', $$UPDATE member_busy_slots SET start_period=5,end_period=4$$, '23514');
SELECT pg_temp.expect_error('period 14', $$UPDATE section_meetings SET end_period=14$$, '23514');
SELECT pg_temp.expect_error('insert bad weeks', $$INSERT INTO section_meetings(section_id,weekday,start_period,end_period,week_range,weeks) VALUES ('B-X02',2,1,2,'[1,2)',ARRAY[0]::smallint[])$$, '23514');
SELECT pg_temp.expect_error('duplicate lock', $$INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('B-P','A','B-X01')$$, '23505');
SELECT pg_temp.expect_error('unknown section', $$INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('B-P','A','MISSING')$$, '23503');
SELECT pg_temp.expect_error('unknown member', $$INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('B-P','MISSING','B-X01')$$, '23503');
SELECT pg_temp.expect_error('unknown plan', $$INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('MISSING','A','B-X01')$$, '23503');
SELECT pg_temp.expect_error('cross semester insert', $$INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('B-P','A','B-XNEXT')$$, '23503');
SELECT pg_temp.expect_error('cross semester update', $$UPDATE member_locked_sections SET section_id='B-XNEXT'$$, '23503');
SELECT pg_temp.expect_error('move lock to other plan', $$UPDATE member_locked_sections SET plan_id='B-Q'$$, '23503');
-- PostgreSQL 15-18 raises 23503 (foreign_key_violation) for ON UPDATE/DELETE RESTRICT;
-- PostgreSQL 19+ raises 23001 (restrict_violation) per SQL standard.
SELECT pg_temp.expect_error('parent plan semester update', $$UPDATE shared_plans SET semester='2027-Spring' WHERE plan_id='B-P'$$, '23503|23001');
SELECT pg_temp.expect_error('parent section semester update', $$UPDATE sections SET semester='2028-Fall' WHERE section_id='B-X01'$$, '23503|23001');
SELECT pg_temp.expect_error('wrong eligibility course', $$INSERT INTO eligibility_rules(template_id,course_code,section_id,eligibility_status) VALUES ('B-T','B-Y','B-X01','allowed')$$, '23503');
SELECT pg_temp.expect_error('eligibility update mismatch', $$UPDATE eligibility_rules SET course_code='B-Y' WHERE section_id='B-X02'$$, '23503');
SELECT pg_temp.expect_error('parent course mismatch', $$UPDATE sections SET course_code='B-Y' WHERE section_id='B-X02'$$, '23503|23001');
SELECT pg_temp.expect_error('delete referenced section', $$DELETE FROM sections WHERE section_id='B-X01'$$, '23503|23001');

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM section_meetings m JOIN member_busy_slots b ON
        m.weekday=b.weekday AND m.start_period<=b.end_period AND b.start_period<=m.end_period
        AND m.weeks && b.weeks WHERE m.section_id='B-X02' AND b.member_id='A') THEN
        RAISE EXCEPTION 'week 9 must not conflict';
    END IF;
    UPDATE member_busy_slots SET weeks=ARRAY[8]::smallint[],week_range='[8,9)' WHERE member_id='A';
    IF NOT EXISTS (SELECT 1 FROM section_meetings m JOIN member_busy_slots b ON
        m.weekday=b.weekday AND m.start_period<=b.end_period AND b.start_period<=m.end_period
        AND m.weeks && b.weeks WHERE m.section_id='B-X02' AND b.member_id='A') THEN
        RAISE EXCEPTION 'week 8 must conflict';
    END IF;
    BEGIN
        DELETE FROM member_locked_sections WHERE plan_id='B-P' AND member_id='A';
        INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('B-P','A','B-X02');
        INSERT INTO member_locked_sections(plan_id,member_id,section_id) VALUES ('B-P','A','MISSING');
        RAISE EXCEPTION 'expected FK failure';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    IF (SELECT array_agg(section_id ORDER BY section_id) FROM member_locked_sections WHERE plan_id='B-P' AND member_id='A')
        IS DISTINCT FROM ARRAY['B-X01']::varchar[] THEN RAISE EXCEPTION 'rollback lost original lock'; END IF;
    DELETE FROM plan_members WHERE plan_id='B-P' AND member_id='A';
    IF EXISTS (SELECT 1 FROM member_locked_sections WHERE plan_id='B-P' AND member_id='A')
        OR EXISTS (SELECT 1 FROM member_busy_slots WHERE plan_id='B-P' AND member_id='A')
        OR EXISTS (SELECT 1 FROM member_completed_courses WHERE plan_id='B-P' AND member_id='A')
    THEN RAISE EXCEPTION 'member cascade failed'; END IF;
    RAISE NOTICE 'PASS week 8/9, atomic rollback, member cascade, valid boundary fixtures';
END;
$$;
ROLLBACK;
