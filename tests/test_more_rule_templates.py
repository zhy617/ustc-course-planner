"""扩充的多学院本/硕培养方案规则模板继承与学分审计单元测试。"""

from __future__ import annotations

from app.services.rule_audit_service import audit_student_credits
from app.services.rule_loader import DEFAULT_RULES_DIR, discover_profiles, resolve_profile, validate_all_rules

NEW_TEMPLATE_IDS = {
    "ustc/shared/undergrad-public-base",
    "ustc/grad/0854/085405-se-2025",
    "ustc/grad/0701/070100-math-2025",
    "ustc/grad/0702/070200-physics-2025",
    "ustc/undergrad/cs/080901-cs-2024",
    "ustc/undergrad/phys/070201-physics-2024",
}


def test_new_multi_college_templates_validate_and_discover():
    resolved = validate_all_rules(DEFAULT_RULES_DIR)
    ids = {item["meta"]["id"] for item in resolved}
    assert NEW_TEMPLATE_IDS.issubset(ids)


def test_software_engineering_085405_inherits_public_base_and_overrides_transfer():
    raw = discover_profiles(DEFAULT_RULES_DIR)
    se = resolve_profile("ustc/grad/0854/085405-se-2025", raw)

    assert se["meta"]["college"] == "软件学院"
    assert se["meta"]["is_abstract"] is False
    rules_by_id = {r["id"]: r for r in se["rules"]}
    assert rules_by_id["foundation-min"]["min"] == 12.0
    assert rules_by_id["pro-combined-min"]["min"] == 21.0
    assert rules_by_id["cross-major-transfer"]["max"] == 2

    audit = audit_student_credits(
        se,
        member_key="SE",
        nickname="软院学生",
        completed_courses=[
            {"code": "EIEN6006P", "name": "高级软件工程", "credits": 3.0, "score": 88},
            {"code": "EIEN6008P", "name": "软件体系结构", "credits": 3.0, "score": 85},
            {"code": "EIEN6011P", "name": "高级数据库技术", "credits": 3.0, "score": 90},
        ],
    )
    by_id = {r["rule_id"]: r for r in audit["rule_results"]}
    assert by_id["se-core-required"]["status"] == "satisfied"
    assert by_id["foundation-min"]["current_value"] == 9.0
    assert by_id["foundation-min"]["gap"] == 3.0


def test_math_and_physics_academic_masters_override_public_fixed():
    raw = discover_profiles(DEFAULT_RULES_DIR)
    for pid in ("ustc/grad/0701/070100-math-2025", "ustc/grad/0702/070200-physics-2025"):
        prof = resolve_profile(pid, raw)
        assert prof["meta"]["degree_level"] == "master_acad"
        pub_codes = [c["code"] for c in prof["pools"]["public_fixed"]["selector"]["courses"]]
        assert pub_codes == ["MARX6102U"]


def test_undergrad_cs_and_physics_inherit_public_base_and_support_honors_substitutions():
    raw = discover_profiles(DEFAULT_RULES_DIR)
    cs_ug = resolve_profile("ustc/undergrad/cs/080901-cs-2024", raw)
    phys_ug = resolve_profile("ustc/undergrad/phys/070201-physics-2024", raw)

    assert "public_politics" in cs_ug["pools"]
    assert "public_general_core" in phys_ug["pools"]

    # 用荣誉课/高阶课替代基础必修课（011704->CS1002A, CS2701->011040, CS3701->011146, 011703->011163）
    audit = audit_student_credits(
        cs_ug,
        member_key="CS_UG",
        nickname="计算机本科生",
        completed_courses=[
            {"code": "011044", "name": "计算机导论", "credits": 1.0},
            {"code": "011704", "name": "计算机系统概论(H)", "credits": 4.0},
            {"code": "CS2502A", "name": "数据结构A", "credits": 4.0},
            {"code": "CS2701", "name": "图论(H)", "credits": 3.0},
            {"code": "CS3701", "name": "算法基础(H)", "credits": 3.5},
            {"code": "011144", "name": "计算机网络", "credits": 3.5},
            {"code": "011703", "name": "编译原理和技术(H)", "credits": 4.0},
        ],
    )
    by_id = {r["rule_id"]: r for r in audit["rule_results"]}
    assert by_id["cs-major-core-required"]["status"] == "satisfied"
