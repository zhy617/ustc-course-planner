"""中科大通用培养方案规则模型与模板校验单元测试。"""

from __future__ import annotations

from copy import deepcopy
import pytest

from app.services.rule_loader import (
    DEFAULT_RULES_DIR,
    RuleValidationError,
    discover_profiles,
    resolve_profile,
    validate_all_rules,
    validate_raw_profile,
)


def test_all_repository_rule_templates_validate_cleanly():
    """仓库内 rules/templates 与 rules/ustc 下的全部 JSON 模板应通过结构、继承与引用校验。"""
    resolved = validate_all_rules(DEFAULT_RULES_DIR)
    ids = {item["meta"]["id"] for item in resolved}
    assert "ustc/shared/grad-public-base" in ids
    assert "ustc/grad/0854/base-2025" in ids
    assert "ustc/grad/0854/085410-ai-2025" in ids
    assert "ustc/grad/0854/085410-ai-saids-2025" in ids


def test_ai_saids_profile_inherits_and_applies_college_overrides():
    """验证人工智能与数据科学学院（085410）规则通过三层继承正确展开并覆盖学院细则。"""
    raw = discover_profiles(DEFAULT_RULES_DIR)
    saids = resolve_profile("ustc/grad/0854/085410-ai-saids-2025", raw)

    # 继承了 0854 基线的 18 门数学类基础课 + 085410 的 12 门专业基础与 17 门专业选修
    assert len(saids["pools"]["math_foundation"]["selector"]["courses"]) == 18
    assert len(saids["pools"]["domain_foundation"]["selector"]["courses"]) == 12
    assert len(saids["pools"]["domain_elective"]["selector"]["courses"]) == 17
    assert saids["pools"]["quality_q"]["selector"] == {"type": "code_regex", "pattern": ".*Q$"}

    rules_by_id = {r["id"]: r for r in saids["rules"]}
    # 数学课至少 1 门
    assert rules_by_id["math-min-one"]["metric"] == "courses"
    assert rules_by_id["math-min-one"]["min"] == 1
    # 专业基础必修课 >= 8 学分
    assert rules_by_id["foundation-min"]["min"] == 8.0
    # 学院细则覆盖：选修+必修 >= 23 学分（原校级基线为 16）
    assert rules_by_id["pro-combined-min"]["min"] == 23.0
    # 学院细则覆盖：外专业认证选修最多 2 门
    assert rules_by_id["cross-major-transfer"]["metric"] == "courses"
    assert rules_by_id["cross-major-transfer"]["max"] == 2
    # 素质课最多认证 3 学分
    assert rules_by_id["quality-cap"]["metric"] == "credits"
    assert rules_by_id["quality-cap"]["max"] == 3.0


def test_official_ai_2025_keeps_university_baseline_16_credits():
    """验证校级 085410 方案保持 16 学分基线，不受子学院细则污染。"""
    raw = discover_profiles(DEFAULT_RULES_DIR)
    official = resolve_profile("ustc/grad/0854/085410-ai-2025", raw)
    rules_by_id = {r["id"]: r for r in official["rules"]}
    assert rules_by_id["pro-combined-min"]["min"] == 16.0
    assert rules_by_id["cross-major-transfer"]["max"] is None


def test_detects_circular_extends():
    raw = {
        "ustc/a": {
            "schema_version": "1.0",
            "extends": "ustc/b",
            "meta": {"id": "ustc/a", "school": "USTC", "degree_level": "undergrad", "title": "A", "cohort_years": [2025], "is_abstract": True},
        },
        "ustc/b": {
            "schema_version": "1.0",
            "extends": "ustc/a",
            "meta": {"id": "ustc/b", "school": "USTC", "degree_level": "undergrad", "title": "B", "cohort_years": [2025], "is_abstract": True},
        },
    }
    with pytest.raises(RuleValidationError, match="循环继承"):
        resolve_profile("ustc/a", raw)


def test_rejects_unknown_override_id_and_missing_pool():
    raw = discover_profiles(DEFAULT_RULES_DIR)
    bad_override = deepcopy(raw)
    bad_override["ustc/grad/0854/085410-ai-saids-2025"]["rule_overrides"].append(
        {"id": "non-existent-rule", "min": 10}
    )
    with pytest.raises(RuleValidationError, match="不存在的规则 ID"):
        resolve_profile("ustc/grad/0854/085410-ai-saids-2025", bad_override)

    bad_pool = {
        "ustc/test/missing-pool": {
            "schema_version": "1.0",
            "meta": {
                "id": "ustc/test/missing-pool",
                "school": "USTC",
                "degree_level": "undergrad",
                "title": "Test",
                "cohort_years": [2025],
                "is_abstract": False,
            },
            "pools": {},
            "rules": [
                {"id": "r1", "type": "threshold", "label": "缺池", "pools": ["ghost_pool"], "metric": "credits", "min": 3}
            ],
        }
    }
    with pytest.raises(RuleValidationError, match="未定义的池"):
        resolve_profile("ustc/test/missing-pool", bad_pool)


def test_rejects_invalid_regex_in_code_regex_pool():
    bad_profile = {
        "schema_version": "1.0",
        "meta": {
            "id": "ustc/test/bad-regex",
            "school": "USTC",
            "degree_level": "undergrad",
            "title": "Bad Regex",
            "cohort_years": [2025],
            "is_abstract": True,
        },
        "pools": {
            "bad": {"label": "非法正则", "selector": {"type": "code_regex", "pattern": "[unclosed"}}
        },
    }
    with pytest.raises(RuleValidationError, match="正则表达式非法"):
        validate_raw_profile(bad_profile)
