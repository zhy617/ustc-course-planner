"""Model 3（便携式学生个人档案 StudentProfile）建模与跨模型引用单元测试。"""

from __future__ import annotations

from copy import deepcopy
import json
import pytest

from app.services.rule_loader import DEFAULT_RULES_DIR
from app.services.student_profile_validator import (
    DEFAULT_EXAMPLES_DIR,
    StudentProfileValidationError,
    validate_student_profile,
    validate_student_profile_examples,
)


def test_model3_examples_pass_validation_and_cross_check_model1():
    validated = validate_student_profile_examples(DEFAULT_EXAMPLES_DIR, DEFAULT_RULES_DIR)
    assert "student-profile-ai.sample.json" in validated


def test_student_profile_rejects_unknown_or_abstract_rule_template():
    sample = json.loads((DEFAULT_EXAMPLES_DIR / "student-profile-ai.sample.json").read_text(encoding="utf-8"))

    unknown_tpl = deepcopy(sample)
    unknown_tpl["academic_rules"]["rule_template_id"] = "ustc/grad/9999/not-exist"
    with pytest.raises(StudentProfileValidationError, match="不存在"):
        validate_student_profile(unknown_tpl, rules_dir=DEFAULT_RULES_DIR)

    abstract_tpl = deepcopy(sample)
    abstract_tpl["academic_rules"]["rule_template_id"] = "ustc/grad/0854/base-2025"
    with pytest.raises(StudentProfileValidationError, match="抽象基线模板"):
        validate_student_profile(abstract_tpl, rules_dir=DEFAULT_RULES_DIR)


def test_student_profile_rejects_invalid_busy_slot_and_duplicate_locks():
    sample = json.loads((DEFAULT_EXAMPLES_DIR / "student-profile-ai.sample.json").read_text(encoding="utf-8"))

    bad_busy = deepcopy(sample)
    bad_busy["schedule"]["busy_slots"][0]["weekday"] = 9
    with pytest.raises(StudentProfileValidationError, match="1..7"):
        validate_student_profile(bad_busy, rules_dir=DEFAULT_RULES_DIR)

    dup_locks = deepcopy(sample)
    dup_locks["schedule"]["locked_section_ids"].append("DSCI6002P.01")
    with pytest.raises(StudentProfileValidationError, match="重复班次 ID"):
        validate_student_profile(dup_locks, rules_dir=DEFAULT_RULES_DIR)
