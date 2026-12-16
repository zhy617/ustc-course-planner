-- C / 07–08。上半部分由 benchmark_queries.py 与 psql 共用。
PREPARE courses_before(text) AS
SELECT DISTINCT c.course_code, c.course_name, c.course_name_en,
       c.credits::float AS credits, c.department, c.education_level, c.course_category
FROM courses c JOIN sections s ON s.course_code = c.course_code
WHERE s.semester = $1
ORDER BY c.course_code;

PREPARE courses_after(text) AS
SELECT c.course_code, c.course_name, c.course_name_en,
       c.credits::float AS credits, c.department, c.education_level, c.course_category
FROM courses c
WHERE EXISTS (
    SELECT 1 FROM sections s
    WHERE s.semester = $1 AND s.course_code = c.course_code
)
ORDER BY c.course_code;

PREPARE meetings(text[]) AS
SELECT meeting_id, section_id, weekday, start_period, end_period, weeks,
       lower(week_range) AS week_start, upper(week_range) - 1 AS week_end, room, instructor
FROM section_meetings
WHERE section_id = ANY($1)
ORDER BY section_id, weekday, start_period, meeting_id;

-- psql only
-- 在只导入 001 和真实快照的独立基准库中运行，事务结束后撤销实验索引。
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL plan_cache_mode = force_custom_plan;
SELECT ARRAY(
    SELECT section_id FROM sections WHERE semester = '2026-Fall'
    ORDER BY course_code, section_no, section_id LIMIT 31
)::text AS ids \gset
EXPLAIN (ANALYZE, BUFFERS) EXECUTE courses_before('2026-Fall');
EXPLAIN (ANALYZE, BUFFERS) EXECUTE courses_after('2026-Fall');
EXPLAIN (ANALYZE, BUFFERS) EXECUTE meetings(:'ids');
\ir ../db/migrations/003_indexes.sql
EXPLAIN (ANALYZE, BUFFERS) EXECUTE meetings(:'ids');
ROLLBACK;
DEALLOCATE courses_before;
DEALLOCATE courses_after;
DEALLOCATE meetings;
