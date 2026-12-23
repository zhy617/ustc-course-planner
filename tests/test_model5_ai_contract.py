"""Model 5（AI 自然语言解析契约与防幻觉选课顾问契约）单元测试。"""

from __future__ import annotations

from copy import deepcopy
import json
import pytest

from app.services.ai_contract_validator import (
    AIContractValidationError,
    DEFAULT_EXAMPLES_DIR,
    validate_ai_advice_contract,
    validate_ai_contract_examples,
    validate_ai_parse_contract,
)


def test_model5_examples_pass_validation():
    validated = validate_ai_contract_examples(DEFAULT_EXAMPLES_DIR)
    assert "ai-parse-rules.sample.json" in validated
    assert "ai-advice-response.sample.json" in validated


def test_ai_parse_enforces_user_confirmation_and_confidence_bounds():
    sample = json.loads((DEFAULT_EXAMPLES_DIR / "ai-parse-rules.sample.json").read_text(encoding="utf-8"))

    unsafe = deepcopy(sample)
    unsafe["response"]["requires_user_confirmation"] = False
    with pytest.raises(AIContractValidationError, match="requires_user_confirmation"):
        validate_ai_parse_contract(unsafe)

    bad_conf = deepcopy(sample)
    bad_conf["response"]["confidence"] = 1.5
    with pytest.raises(AIContractValidationError, match="0..1"):
        validate_ai_parse_contract(bad_conf)


def test_ai_advice_blocks_hallucinated_section_id():
    sample = json.loads((DEFAULT_EXAMPLES_DIR / "ai-advice-response.sample.json").read_text(encoding="utf-8"))

    hallucinated = deepcopy(sample)
    hallucinated["response"]["recommendations"][0]["section_id"] = "FAKE9999P.01"
    with pytest.raises(AIContractValidationError, match="防幻觉 Grounding 失败"):
        validate_ai_advice_contract(hallucinated)

    bad_rank = deepcopy(sample)
    bad_rank["response"]["recommendations"][0]["rank"] = 2
    with pytest.raises(AIContractValidationError, match="rank 应为 1"):
        validate_ai_advice_contract(bad_rank)


def test_advisor_groups_must_match_the_allowlist():
    sample = json.loads((DEFAULT_EXAMPLES_DIR / "ai-advice-response.sample.json").read_text(encoding="utf-8"))
    row = {"section_id": "COMP6108P.01", "reason": "可同修", "missing_schedule": False}
    groups = {"available": [row], "pending": [], "blocked": []}
    sample["response"]["groups"] = groups
    validate_ai_advice_contract(sample)
    groups["blocked"].append(row)
    with pytest.raises(AIContractValidationError):
        validate_ai_advice_contract(sample)
    groups["available"] = []
    with pytest.raises(AIContractValidationError):
        validate_ai_advice_contract(sample)
    groups["blocked"] = []
    with pytest.raises(AIContractValidationError):
        validate_ai_advice_contract(sample)
