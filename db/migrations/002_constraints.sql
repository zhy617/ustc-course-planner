-- B / task 05. PostgreSQL 15+; apply AFTER 001, exactly once.
-- Transaction owned by app.db.run_migrations (or psql --single-transaction).
-- Invalid legacy rows abort the whole migration; no data is deleted.

CREATE FUNCTION valid_schedule_weeks(w smallint[], r int4range)
RETURNS boolean LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT COALESCE(
        array_ndims(w) = 1 AND array_lower(w, 1) = 1
        AND cardinality(w) >= 1
        AND NOT EXISTS (SELECT 1 FROM unnest(w) AS x WHERE x IS NULL OR x < 1 OR x > 30)
        AND cardinality(w) = (SELECT count(DISTINCT x) FROM unnest(w) AS x)
        AND r = (SELECT int4range(min(x)::int, max(x)::int, '[]') FROM unnest(w) AS x),
        false);
$$;

ALTER TABLE section_meetings ADD CONSTRAINT chk_meetings_weeks_consistent
    CHECK (valid_schedule_weeks(weeks, week_range));
ALTER TABLE member_busy_slots ADD CONSTRAINT chk_busy_weeks_consistent
    CHECK (valid_schedule_weeks(weeks, week_range));

-- Composite FKs enforce cross-table invariants even for concurrent writes and
-- parent updates. These UNIQUE constraints support integrity, not C's tuning.
ALTER TABLE shared_plans ADD CONSTRAINT uq_plans_id_semester UNIQUE (plan_id, semester);
ALTER TABLE sections ADD CONSTRAINT uq_sections_id_semester UNIQUE (section_id, semester);
ALTER TABLE sections ADD CONSTRAINT uq_sections_id_course UNIQUE (section_id, course_code);

ALTER TABLE member_locked_sections ADD COLUMN semester varchar(32);
UPDATE member_locked_sections AS l SET semester = p.semester
FROM shared_plans AS p WHERE p.plan_id = l.plan_id;
ALTER TABLE member_locked_sections ALTER COLUMN semester SET NOT NULL;

CREATE FUNCTION fill_lock_semester() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- The extra column is derived; old callers keep their three-column INSERT.
    SELECT p.semester INTO NEW.semester FROM shared_plans p WHERE p.plan_id = NEW.plan_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown plan: %', NEW.plan_id USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_fill_lock_semester BEFORE INSERT OR UPDATE ON member_locked_sections
FOR EACH ROW EXECUTE FUNCTION fill_lock_semester();

ALTER TABLE member_locked_sections ADD CONSTRAINT fk_locks_plan_semester
    FOREIGN KEY (plan_id, semester) REFERENCES shared_plans(plan_id, semester)
    ON UPDATE RESTRICT ON DELETE CASCADE;
ALTER TABLE member_locked_sections ADD CONSTRAINT fk_locks_section_semester
    FOREIGN KEY (section_id, semester) REFERENCES sections(section_id, semester)
    ON UPDATE RESTRICT ON DELETE RESTRICT;
ALTER TABLE eligibility_rules ADD CONSTRAINT fk_eligibility_section_course
    FOREIGN KEY (section_id, course_code) REFERENCES sections(section_id, course_code)
    ON UPDATE RESTRICT ON DELETE CASCADE;

INSERT INTO schema_migrations(filename) VALUES ('002_constraints.sql');
