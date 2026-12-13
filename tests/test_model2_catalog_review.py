"""Model 2（教务开课快照 CatalogSnapshot 与评课社区快照 ReviewSnapshot）单元测试。"""

from __future__ import annotations

from copy import deepcopy
import json
import pytest

from app.services.catalog_review_validator import (
    CatalogReviewValidationError,
    DEFAULT_EXAMPLES_DIR,
    validate_catalog_and_review_examples,
    validate_catalog_snapshot,
    validate_review_snapshot,
)


def test_model2_examples_pass_validation():
    validated = validate_catalog_and_review_examples(DEFAULT_EXAMPLES_DIR)
    assert "catalog-2026-fall.sample.json" in validated
    assert "reviews-2026-fall.sample.json" in validated


def test_catalog_rejects_duplicate_section_id_and_invalid_periods():
    sample = json.loads((DEFAULT_EXAMPLES_DIR / "catalog-2026-fall.sample.json").read_text(encoding="utf-8"))

    dup = deepcopy(sample)
    dup["sections"].append(deepcopy(dup["sections"][0]))
    with pytest.raises(CatalogReviewValidationError, match="重复 section_id"):
        validate_catalog_snapshot(dup)

    bad_period = deepcopy(sample)
    bad_period["sections"][0]["meetings"][0]["start_period"] = 5
    bad_period["sections"][0]["meetings"][0]["end_period"] = 3
    with pytest.raises(CatalogReviewValidationError, match="end_period"):
        validate_catalog_snapshot(bad_period)

    dup_weeks = deepcopy(sample)
    dup_weeks["sections"][0]["meetings"][0]["weeks"] = [1, 2, 2]
    with pytest.raises(CatalogReviewValidationError, match="重复周次"):
        validate_catalog_snapshot(dup_weeks)


def test_review_rejects_duplicate_course_teacher_and_out_of_range_score():
    sample = json.loads((DEFAULT_EXAMPLES_DIR / "reviews-2026-fall.sample.json").read_text(encoding="utf-8"))

    dup = deepcopy(sample)
    dup["reviews"].append(deepcopy(dup["reviews"][0]))
    with pytest.raises(CatalogReviewValidationError, match="重复评课键"):
        validate_review_snapshot(dup)

    bad_score = deepcopy(sample)
    bad_score["reviews"][0]["icourse_score"] = 10.5
    with pytest.raises(CatalogReviewValidationError, match="0..10"):
        validate_review_snapshot(bad_score)
