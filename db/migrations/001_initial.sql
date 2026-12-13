-- 001_initial.sql
-- Model 4：科大选课助手 PostgreSQL 统一关系存储与约束基础表结构
-- 完整承接：
--   Domain A: 迁移与数据溯源（schema_migrations, source_records）
--   Domain B: Model 1 通用培养方案与学分规则（rule_templates, rule_pools, rule_constraints）
--   Domain C: Model 2 教务开课与评课社区（courses, sections, section_meetings, course_reviews, eligibility_rules）
--   Domain D: Model 3 共享计划与便携式学生档案（shared_plans, plan_members, member_completed_courses, member_locked_sections, member_busy_slots）
--
-- 说明：
--   1. 本脚本仅建基础表结构与静态实体/参照完整性约束；
--   2. 进阶业务约束与反例验证由 B 在 002_constraints.sql 中扩展；
--   3. B-tree / GIN / GiST / 部分索引由 C 在 003_indexes.sql 中结合 EXPLAIN (ANALYZE, BUFFERS) 调优落地。

-- ============================================================================
-- Domain A: 迁移记录与数据来源溯源
-- ============================================================================

CREATE TABLE IF NOT EXISTS schema_migrations (
    filename VARCHAR(255) PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS source_records (
    source_id VARCHAR(64) PRIMARY KEY,
    title TEXT NOT NULL,
    source_url TEXT,
    applicable_scope TEXT NOT NULL,
    fetched_at TIMESTAMPTZ,
    verified_at DATE,
    notes TEXT
);

-- ============================================================================
-- Domain B: Model 1 — 通用培养方案与学分规则（支持全校本/硕/博及多继承）
-- ============================================================================

CREATE TABLE IF NOT EXISTS rule_templates (
    template_id VARCHAR(128) PRIMARY KEY,
    school VARCHAR(32) NOT NULL DEFAULT 'USTC',
    degree_level VARCHAR(16) NOT NULL CHECK (
        degree_level IN ('undergrad', 'master_acad', 'master_prof', 'phd', 'direct_phd')
    ),
    college TEXT,
    category_code VARCHAR(32),
    major_code VARCHAR(32),
    major_name TEXT,
    track TEXT,
    title TEXT NOT NULL,
    cohort_years INTEGER[] NOT NULL CHECK (cardinality(cohort_years) >= 1),
    extends TEXT[] NOT NULL DEFAULT '{}'::TEXT[],
    is_abstract BOOLEAN NOT NULL DEFAULT FALSE,
    equivalents JSONB NOT NULL DEFAULT '[]'::jsonb,
    substitutions JSONB NOT NULL DEFAULT '[]'::jsonb,
    meta JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_id VARCHAR(64) REFERENCES source_records(source_id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rule_pools (
    pool_id BIGSERIAL PRIMARY KEY,
    template_id VARCHAR(128) NOT NULL REFERENCES rule_templates(template_id) ON DELETE CASCADE,
    pool_key VARCHAR(64) NOT NULL,
    label TEXT NOT NULL,
    selector_type VARCHAR(24) NOT NULL CHECK (
        selector_type IN ('course_list', 'code_regex', 'dept_filter', 'manual_tag', 'milestone_list')
    ),
    selector_config JSONB NOT NULL,
    note TEXT,
    CONSTRAINT uq_rule_pools_template_key UNIQUE (template_id, pool_key)
);

CREATE TABLE IF NOT EXISTS rule_constraints (
    constraint_id BIGSERIAL PRIMARY KEY,
    template_id VARCHAR(128) NOT NULL REFERENCES rule_templates(template_id) ON DELETE CASCADE,
    rule_key VARCHAR(64) NOT NULL,
    rule_type VARCHAR(24) NOT NULL CHECK (
        rule_type IN ('require_all', 'threshold', 'cap_transfer', 'at_least_k_of', 'grade_policy')
    ),
    label TEXT NOT NULL,
    target_pools TEXT[] NOT NULL DEFAULT '{}'::TEXT[],
    source_pool VARCHAR(64),
    target_transfer_pool VARCHAR(64),
    metric VARCHAR(16) CHECK (metric IS NULL OR metric IN ('credits', 'courses')),
    min_val NUMERIC(5, 1) CHECK (min_val IS NULL OR min_val >= 0),
    max_val NUMERIC(5, 1) CHECK (max_val IS NULL OR max_val >= 0),
    requires_approval BOOLEAN NOT NULL DEFAULT FALSE,
    rule_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT uq_rule_constraints_template_key UNIQUE (template_id, rule_key),
    CONSTRAINT chk_rule_constraints_min_le_max CHECK (
        min_val IS NULL OR max_val IS NULL OR max_val >= min_val
    )
);

-- ============================================================================
-- Domain C: Model 2 — 教务学期开课快照、精准时段、评课口碑与报名资格
-- ============================================================================

CREATE TABLE IF NOT EXISTS courses (
    course_code VARCHAR(32) PRIMARY KEY,
    course_name TEXT NOT NULL,
    course_name_en TEXT,
    credits NUMERIC(3, 1) NOT NULL CHECK (credits > 0),
    total_hours NUMERIC(5, 1) CHECK (total_hours IS NULL OR total_hours >= 0),
    department TEXT,
    education_level VARCHAR(16) CHECK (
        education_level IS NULL OR education_level IN ('undergrad', 'grad', 'both')
    ),
    course_category TEXT
);

CREATE TABLE IF NOT EXISTS sections (
    section_id VARCHAR(64) PRIMARY KEY,
    ustc_lesson_id INTEGER,
    semester VARCHAR(32) NOT NULL,
    course_code VARCHAR(32) NOT NULL REFERENCES courses(course_code) ON DELETE RESTRICT,
    section_no VARCHAR(32) NOT NULL,
    instructors TEXT[] NOT NULL DEFAULT '{}'::TEXT[],
    campus TEXT,
    course_type TEXT,
    exam_mode TEXT,
    teach_lang TEXT,
    capacity INTEGER CHECK (capacity IS NULL OR capacity >= 0),
    enrolled_count INTEGER CHECK (enrolled_count IS NULL OR enrolled_count >= 0),
    target_admin_classes TEXT[] NOT NULL DEFAULT '{}'::TEXT[],
    raw_schedule_text TEXT,
    extra JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_id VARCHAR(64) REFERENCES source_records(source_id) ON DELETE SET NULL,
    CONSTRAINT uq_sections_semester_course_no UNIQUE (semester, course_code, section_no)
);

CREATE TABLE IF NOT EXISTS section_meetings (
    meeting_id BIGSERIAL PRIMARY KEY,
    section_id VARCHAR(64) NOT NULL REFERENCES sections(section_id) ON DELETE CASCADE,
    weekday SMALLINT NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    start_period SMALLINT NOT NULL CHECK (start_period BETWEEN 1 AND 13),
    end_period SMALLINT NOT NULL CHECK (end_period BETWEEN start_period AND 13),
    week_range INT4RANGE NOT NULL CHECK (NOT isempty(week_range)),
    weeks SMALLINT[] NOT NULL CHECK (cardinality(weeks) >= 1),
    room TEXT,
    instructor TEXT
);

CREATE TABLE IF NOT EXISTS course_reviews (
    review_id BIGSERIAL PRIMARY KEY,
    course_code VARCHAR(32) NOT NULL REFERENCES courses(course_code) ON DELETE CASCADE,
    instructor_name TEXT NOT NULL,
    icourse_page_id INTEGER,
    icourse_url TEXT,
    icourse_score NUMERIC(3, 1) CHECK (
        icourse_score IS NULL OR (icourse_score >= 0 AND icourse_score <= 10)
    ),
    review_count INTEGER NOT NULL DEFAULT 0 CHECK (review_count >= 0),
    workload_tag TEXT,
    grading_tag TEXT,
    summary_text TEXT,
    student_comments JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_id VARCHAR(64) REFERENCES source_records(source_id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_course_reviews_course_instructor UNIQUE (course_code, instructor_name)
);

CREATE TABLE IF NOT EXISTS eligibility_rules (
    rule_id BIGSERIAL PRIMARY KEY,
    template_id VARCHAR(128) NOT NULL REFERENCES rule_templates(template_id) ON DELETE CASCADE,
    course_code VARCHAR(32) NOT NULL REFERENCES courses(course_code) ON DELETE CASCADE,
    section_id VARCHAR(64) REFERENCES sections(section_id) ON DELETE CASCADE,
    eligibility_status VARCHAR(16) NOT NULL CHECK (
        eligibility_status IN ('allowed', 'denied', 'unknown')
    ),
    rule_detail TEXT,
    extra_conditions JSONB NOT NULL DEFAULT '{}'::jsonb,
    source_id VARCHAR(64) REFERENCES source_records(source_id) ON DELETE SET NULL
);

-- ============================================================================
-- Domain D: Model 3 — 免账号共享选课计划与便携式学生档案落表
-- ============================================================================

CREATE TABLE IF NOT EXISTS shared_plans (
    plan_id VARCHAR(64) PRIMARY KEY,
    title TEXT NOT NULL,
    semester VARCHAR(32) NOT NULL,
    target_course_code VARCHAR(32) REFERENCES courses(course_code) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS plan_members (
    plan_id VARCHAR(64) NOT NULL REFERENCES shared_plans(plan_id) ON DELETE CASCADE,
    member_id VARCHAR(32) NOT NULL,
    nickname TEXT NOT NULL,
    degree_level VARCHAR(16) NOT NULL CHECK (
        degree_level IN ('undergrad', 'master_acad', 'master_prof', 'phd', 'direct_phd')
    ),
    college TEXT,
    major_name TEXT,
    cohort_year INTEGER CHECK (cohort_year IS NULL OR cohort_year BETWEEN 2015 AND 2040),
    rule_template_id VARCHAR(128) REFERENCES rule_templates(template_id) ON DELETE RESTRICT,
    sort_order SMALLINT NOT NULL DEFAULT 0,
    rule_overrides JSONB NOT NULL DEFAULT '[]'::jsonb,
    custom_rules JSONB NOT NULL DEFAULT '[]'::jsonb,
    course_overrides JSONB NOT NULL DEFAULT '{}'::jsonb,
    completed_milestones JSONB NOT NULL DEFAULT '[]'::jsonb,
    wishlist_course_codes TEXT[] NOT NULL DEFAULT '{}'::TEXT[],
    preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (plan_id, member_id)
);

-- 注：member_completed_courses.course_code 刻意不强外键绑定当学期 courses 表，
--     因为学生过往学期已修课程（如 2023 秋）可能不在本学期开课快照中。
CREATE TABLE IF NOT EXISTS member_completed_courses (
    record_id BIGSERIAL PRIMARY KEY,
    plan_id VARCHAR(64) NOT NULL,
    member_id VARCHAR(32) NOT NULL,
    course_code VARCHAR(32) NOT NULL,
    course_name TEXT,
    credits NUMERIC(3, 1) NOT NULL CHECK (credits >= 0),
    score NUMERIC(5, 2) CHECK (score IS NULL OR (score >= 0 AND score <= 100)),
    passed BOOLEAN NOT NULL DEFAULT TRUE,
    semester VARCHAR(32),
    tags TEXT[] NOT NULL DEFAULT '{}'::TEXT[],
    status VARCHAR(16) NOT NULL DEFAULT 'completed' CHECK (
        status IN ('completed', 'in_progress', 'waived')
    ),
    CONSTRAINT fk_completed_plan_member FOREIGN KEY (plan_id, member_id)
        REFERENCES plan_members(plan_id, member_id) ON DELETE CASCADE,
    CONSTRAINT uq_member_completed_course UNIQUE (plan_id, member_id, course_code)
);

CREATE TABLE IF NOT EXISTS member_locked_sections (
    lock_id BIGSERIAL PRIMARY KEY,
    plan_id VARCHAR(64) NOT NULL,
    member_id VARCHAR(32) NOT NULL,
    section_id VARCHAR(64) NOT NULL REFERENCES sections(section_id) ON DELETE RESTRICT,
    locked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_locks_plan_member FOREIGN KEY (plan_id, member_id)
        REFERENCES plan_members(plan_id, member_id) ON DELETE CASCADE,
    CONSTRAINT uq_member_locked_section UNIQUE (plan_id, member_id, section_id)
);

CREATE TABLE IF NOT EXISTS member_busy_slots (
    slot_id BIGSERIAL PRIMARY KEY,
    plan_id VARCHAR(64) NOT NULL,
    member_id VARCHAR(32) NOT NULL,
    label TEXT NOT NULL,
    weekday SMALLINT NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    start_period SMALLINT NOT NULL CHECK (start_period BETWEEN 1 AND 13),
    end_period SMALLINT NOT NULL CHECK (end_period BETWEEN start_period AND 13),
    week_range INT4RANGE NOT NULL CHECK (NOT isempty(week_range)),
    weeks SMALLINT[] NOT NULL CHECK (cardinality(weeks) >= 1),
    hard BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT fk_busy_plan_member FOREIGN KEY (plan_id, member_id)
        REFERENCES plan_members(plan_id, member_id) ON DELETE CASCADE
);

INSERT INTO schema_migrations (filename)
VALUES ('001_initial.sql')
ON CONFLICT (filename) DO NOTHING;
