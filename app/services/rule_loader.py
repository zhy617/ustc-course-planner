"""通用培养方案规则模板加载、多基线继承合并与完整性校验器（零外部依赖）。"""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_RULES_DIR = PROJECT_ROOT / "rules"

VALID_DEGREE_LEVELS = {"undergrad", "master_acad", "master_prof", "phd", "direct_phd"}
VALID_SELECTOR_TYPES = {"course_list", "code_regex", "dept_filter", "manual_tag", "milestone_list"}
VALID_RULE_TYPES = {"require_all", "threshold", "cap_transfer", "at_least_k_of", "grade_policy"}
VALID_METRICS = {"credits", "courses"}
VALID_OVERRIDE_FIELDS = {"disabled", "label", "pools", "metric", "min", "max", "requires_approval", "note"}


class RuleValidationError(ValueError):
    """规则 JSON 结构、继承关系或引用完整性校验失败。"""


def _normalize_extends(raw_extends: Any) -> list[str]:
    if raw_extends is None:
        return []
    if isinstance(raw_extends, str):
        return [raw_extends]
    if isinstance(raw_extends, list) and all(isinstance(x, str) and x for x in raw_extends):
        return list(raw_extends)
    raise RuleValidationError("extends 必须为非空字符串或非空字符串数组")


def validate_raw_profile(
    profile: dict[str, Any],
    *,
    expected_id: str | None = None,
    is_starter_template: bool = False,
) -> None:
    """校验单个规则 JSON 文件的基础结构与字段合法性。"""
    if not isinstance(profile, dict):
        raise RuleValidationError("规则文件根节点必须是 JSON 对象")

    if profile.get("schema_version") != "1.0":
        raise RuleValidationError(f"不支持的 schema_version: {profile.get('schema_version')!r}（当前仅支持 '1.0'）")

    _normalize_extends(profile.get("extends"))

    meta = profile.get("meta")
    if not isinstance(meta, dict):
        raise RuleValidationError("缺少 meta 对象")

    for req_field in ("id", "school", "degree_level", "title", "cohort_years", "is_abstract"):
        if req_field not in meta:
            raise RuleValidationError(f"meta 缺少必填字段: {req_field}")

    profile_id = meta["id"]
    if not isinstance(profile_id, str) or not profile_id:
        raise RuleValidationError("meta.id 必须为非空字符串")
    if not is_starter_template and not re.fullmatch(r"[a-z0-9/_-]+", profile_id):
        raise RuleValidationError(f"meta.id 格式不合法: {profile_id!r}（仅允许小写字母、数字、/、_、-）")
    if expected_id is not None and profile_id != expected_id:
        raise RuleValidationError(f"meta.id ({profile_id!r}) 与文件路径不匹配（应为 {expected_id!r}）")

    if meta["degree_level"] not in VALID_DEGREE_LEVELS:
        raise RuleValidationError(f"非法的 meta.degree_level: {meta['degree_level']!r}")

    cohorts = meta["cohort_years"]
    if not isinstance(cohorts, list) or not cohorts or not all(isinstance(y, int) for y in cohorts):
        raise RuleValidationError("meta.cohort_years 必须为非空整数数组")

    if not isinstance(meta["is_abstract"], bool):
        raise RuleValidationError("meta.is_abstract 必须为布尔值")

    # 校验 pools
    pools = profile.get("pools", {})
    if not isinstance(pools, dict):
        raise RuleValidationError("pools 必须为对象")
    for pool_key, pool_def in pools.items():
        _validate_pool(pool_key, pool_def)

    # 校验 rules
    rules = profile.get("rules", [])
    if not isinstance(rules, list):
        raise RuleValidationError("rules 必须为数组")
    for rule in rules:
        _validate_rule(rule)

    # 校验 rule_overrides
    overrides = profile.get("rule_overrides", [])
    if not isinstance(overrides, list):
        raise RuleValidationError("rule_overrides 必须为数组")
    for ov in overrides:
        if not isinstance(ov, dict) or not ov.get("id"):
            raise RuleValidationError("rule_overrides 中每条记录都必须包含非空 id")
        unknown_keys = set(ov.keys()) - {"id"} - VALID_OVERRIDE_FIELDS
        if unknown_keys:
            raise RuleValidationError(f"rule_overrides[{ov['id']}] 包含不支持的字段: {sorted(unknown_keys)}")


def _validate_pool(pool_key: str, pool_def: Any) -> None:
    if not isinstance(pool_def, dict):
        raise RuleValidationError(f"pool '{pool_key}' 必须是对象")
    if not pool_def.get("label"):
        raise RuleValidationError(f"pool '{pool_key}' 缺少 label")
    selector = pool_def.get("selector")
    if not isinstance(selector, dict):
        raise RuleValidationError(f"pool '{pool_key}' 缺少 selector 对象")

    sel_type = selector.get("type")
    if sel_type not in VALID_SELECTOR_TYPES:
        raise RuleValidationError(f"pool '{pool_key}' 使用了不支持的 selector.type: {sel_type!r}")

    if sel_type == "course_list":
        courses = selector.get("courses")
        if not isinstance(courses, list) or not courses:
            raise RuleValidationError(f"pool '{pool_key}' 的 courses 必须为非空数组")
        for idx, c in enumerate(courses):
            if not isinstance(c, dict) or not c.get("name") or not isinstance(c.get("credits"), (int, float)):
                raise RuleValidationError(f"pool '{pool_key}'.courses[{idx}] 必须包含 name 与数值型 credits")
    elif sel_type == "code_regex":
        pattern = selector.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise RuleValidationError(f"pool '{pool_key}' 缺少有效的 pattern")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise RuleValidationError(f"pool '{pool_key}' 的正则表达式非法 ({pattern!r}): {exc}") from exc
    elif sel_type == "manual_tag":
        if not isinstance(selector.get("tag"), str) or not selector["tag"]:
            raise RuleValidationError(f"pool '{pool_key}' 缺少非空 tag")
    elif sel_type == "milestone_list":
        items = selector.get("items")
        if not isinstance(items, list) or not items:
            raise RuleValidationError(f"pool '{pool_key}' 的 items 必须为非空数组")
        for idx, item in enumerate(items):
            if not isinstance(item, dict) or not item.get("code") or not item.get("name"):
                raise RuleValidationError(f"pool '{pool_key}'.items[{idx}] 必须包含 code 与 name")


def _validate_rule(rule: Any) -> None:
    if not isinstance(rule, dict):
        raise RuleValidationError("rule 必须是对象")
    rule_id = rule.get("id")
    rule_type = rule.get("type")
    if not rule_id or not rule.get("label"):
        raise RuleValidationError(f"rule 缺少 id 或 label: {rule!r}")
    if rule_type not in VALID_RULE_TYPES:
        raise RuleValidationError(f"rule '{rule_id}' 的 type 不合法: {rule_type!r}")

    if rule_type == "require_all":
        if not rule.get("pool") and not rule.get("codes"):
            raise RuleValidationError(f"require_all 规则 '{rule_id}' 必须提供 pool 或 codes")
    elif rule_type == "threshold":
        if not isinstance(rule.get("pools"), list) or not rule["pools"]:
            raise RuleValidationError(f"threshold 规则 '{rule_id}' 必须提供非空 pools 数组")
        if rule.get("metric") not in VALID_METRICS:
            raise RuleValidationError(f"threshold 规则 '{rule_id}' 的 metric 必须为 credits 或 courses")
    elif rule_type == "cap_transfer":
        if not rule.get("source_pool") or not rule.get("target_pool"):
            raise RuleValidationError(f"cap_transfer 规则 '{rule_id}' 必须提供 source_pool 与 target_pool")
        if rule.get("metric") not in VALID_METRICS:
            raise RuleValidationError(f"cap_transfer 规则 '{rule_id}' 的 metric 必须为 credits 或 courses")
    elif rule_type == "at_least_k_of":
        sub_rules = rule.get("sub_rules")
        k = rule.get("k")
        if not isinstance(sub_rules, list) or not sub_rules:
            raise RuleValidationError(f"at_least_k_of 规则 '{rule_id}' 必须提供非空 sub_rules")
        if not isinstance(k, int) or k < 1 or k > len(sub_rules):
            raise RuleValidationError(f"at_least_k_of 规则 '{rule_id}' 的 k={k!r} 超出 sub_rules 范围")
        for sub in sub_rules:
            _validate_rule(sub)


def discover_profiles(rules_dir: Path = DEFAULT_RULES_DIR) -> dict[str, dict[str, Any]]:
    """扫描 rules/ustc/**/*.json 并按 meta.id 索引返回所有原始规则模板。"""
    ustc_dir = rules_dir / "ustc"
    if not ustc_dir.is_dir():
        return {}

    profiles: dict[str, dict[str, Any]] = {}
    for path in sorted(ustc_dir.rglob("*.json")):
        rel_id = path.relative_to(rules_dir).with_suffix("").as_posix()
        data = json.loads(path.read_text(encoding="utf-8"))
        validate_raw_profile(data, expected_id=rel_id)
        if rel_id in profiles:
            raise RuleValidationError(f"发现重复规则 ID: {rel_id}")
        profiles[rel_id] = data
    return profiles


def resolve_profile(
    profile_id: str,
    raw_profiles: dict[str, dict[str, Any]],
    *,
    _visiting: tuple[str, ...] = (),
) -> dict[str, Any]:
    """按 extends 多继承链展开合并 pools、rules、rule_overrides、equivalents 与 substitutions。"""
    if profile_id in _visiting:
        cycle = " -> ".join([*_visiting, profile_id])
        raise RuleValidationError(f"检测到循环继承: {cycle}")
    if profile_id not in raw_profiles:
        raise RuleValidationError(f"引用的父模板不存在: {profile_id!r}")

    current = raw_profiles[profile_id]
    parents = _normalize_extends(current.get("extends"))

    merged_pools: dict[str, Any] = {}
    merged_rules: list[dict[str, Any]] = []
    merged_equivalents: list[list[str]] = []
    merged_substitutions: list[dict[str, Any]] = []

    for parent_id in parents:
        resolved_parent = resolve_profile(parent_id, raw_profiles, _visiting=(*_visiting, profile_id))
        merged_pools.update(deepcopy(resolved_parent["pools"]))
        for p_rule in resolved_parent["rules"]:
            _upsert_rule(merged_rules, deepcopy(p_rule))
        merged_equivalents.extend(deepcopy(resolved_parent["equivalents"]))
        merged_substitutions.extend(deepcopy(resolved_parent["substitutions"]))

    # 合并当前文件的 pools、rules、equivalents、substitutions
    merged_pools.update(deepcopy(current.get("pools", {})))
    for rule in current.get("rules", []):
        _upsert_rule(merged_rules, deepcopy(rule))
    merged_equivalents.extend(deepcopy(current.get("equivalents", [])))
    merged_substitutions.extend(deepcopy(current.get("substitutions", [])))

    # 应用当前文件的 rule_overrides
    for ov in current.get("rule_overrides", []):
        target_id = ov["id"]
        matched = next((r for r in merged_rules if r["id"] == target_id), None)
        if matched is None:
            raise RuleValidationError(f"模板 '{profile_id}' 的 rule_overrides 引用了不存在的规则 ID: {target_id!r}")
        if ov.get("disabled") is True:
            merged_rules = [r for r in merged_rules if r["id"] != target_id]
            continue
        for field, val in ov.items():
            if field in ("id", "disabled"):
                continue
            matched[field] = deepcopy(val)

    resolved = {
        "schema_version": current["schema_version"],
        "meta": deepcopy(current["meta"]),
        "resolved_extends": parents,
        "pools": merged_pools,
        "rules": merged_rules,
        "equivalents": merged_equivalents,
        "substitutions": merged_substitutions,
    }

    if not resolved["meta"]["is_abstract"]:
        _validate_resolved_references(profile_id, resolved)

    return resolved


def _upsert_rule(rules_list: list[dict[str, Any]], new_rule: dict[str, Any]) -> None:
    for idx, existing in enumerate(rules_list):
        if existing["id"] == new_rule["id"]:
            rules_list[idx] = new_rule
            return
    rules_list.append(new_rule)


def _validate_resolved_references(profile_id: str, resolved: dict[str, Any]) -> None:
    """对具体可使用的规则模板（is_abstract=False）检查所有规则引用的池均已定义。"""
    defined_pools = set(resolved["pools"].keys())
    virtual_targets: set[str] = set()

    def _collect_virtual_targets(rules: list[dict[str, Any]]) -> None:
        for r in rules:
            if r["type"] == "cap_transfer":
                virtual_targets.add(r["target_pool"])
            elif r["type"] == "at_least_k_of":
                _collect_virtual_targets(r["sub_rules"])

    _collect_virtual_targets(resolved["rules"])
    valid_pool_names = defined_pools | virtual_targets

    def _check_rules(rules: list[dict[str, Any]]) -> None:
        for r in rules:
            rid = r["id"]
            rtype = r["type"]
            if rtype == "require_all" and r.get("pool"):
                if r["pool"] not in valid_pool_names:
                    raise RuleValidationError(f"模板 '{profile_id}' 规则 '{rid}' 引用了未定义的池: {r['pool']!r}")
            elif rtype == "threshold":
                for pname in r["pools"]:
                    if pname not in valid_pool_names:
                        raise RuleValidationError(f"模板 '{profile_id}' 规则 '{rid}' 引用了未定义的池: {pname!r}")
            elif rtype == "cap_transfer":
                if r["source_pool"] not in valid_pool_names:
                    raise RuleValidationError(
                        f"模板 '{profile_id}' 规则 '{rid}' 的 source_pool 未定义: {r['source_pool']!r}"
                    )
            elif rtype == "grade_policy":
                for pname in r.get("weighted_avg_pools", []):
                    if pname not in valid_pool_names:
                        raise RuleValidationError(f"模板 '{profile_id}' 规则 '{rid}' 引用了未定义的池: {pname!r}")
            elif rtype == "at_least_k_of":
                _check_rules(r["sub_rules"])

    _check_rules(resolved["rules"])


def validate_all_rules(rules_dir: Path = DEFAULT_RULES_DIR) -> list[dict[str, Any]]:
    """校验 rules/templates 与 rules/ustc 下的全部 JSON 文件，返回所有已解析模板。"""
    templates_dir = rules_dir / "templates"
    if templates_dir.is_dir():
        for tpl_path in sorted(templates_dir.glob("*.json")):
            data = json.loads(tpl_path.read_text(encoding="utf-8"))
            validate_raw_profile(data, is_starter_template=True)

    raw_profiles = discover_profiles(rules_dir)
    resolved_list: list[dict[str, Any]] = []
    for pid in sorted(raw_profiles.keys()):
        resolved_list.append(resolve_profile(pid, raw_profiles))
    return resolved_list
