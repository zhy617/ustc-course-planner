"""Model 1 + Model 3 通用规则审计与上限截断引擎单元测试（零数据库依赖）。"""

from __future__ import annotations

from app.services.rule_audit_service import audit_student_credits, evaluate_candidate_credit_impact
from app.services.rule_loader import DEFAULT_RULES_DIR, discover_profiles, resolve_profile


def test_saids_ai_credit_audit_caps_and_overflow():
    """验证人工智能与数据科学学院细则：数学>=1、必修>=8、必修+选修>=23、外专业<=2门、素质课<=3学分。"""
    raw = discover_profiles(DEFAULT_RULES_DIR)
    profile = resolve_profile("ustc/grad/0854/085410-ai-saids-2025", raw)

    completed = [
        {"code": "INFO6101P", "name": "矩阵分析与应用", "credits": 3.0, "score": 86},
        {"code": "DSCI6002P", "name": "深度学习", "credits": 4.0, "score": 90},
        {"code": "COMP6109P", "name": "高级人工智能", "credits": 3.0, "score": 84},
        # 3 门外专业认证选修课 -> 触发最多 2 门上限，第 3 门被截断
        {"code": "OUT101P", "name": "外专业课1", "credits": 3.0, "tags": ["cross_major_elective"]},
        {"code": "OUT102P", "name": "外专业课2", "credits": 3.0, "tags": ["cross_major_elective"]},
        {"code": "OUT103P", "name": "外专业课3", "credits": 3.0, "tags": ["cross_major_elective"]},
        # 2 门 2 学分素质课（Q 后缀）-> 共 4 学分，触发最多 3 学分上限，截断 1.0 学分
        {"code": "ARTS6001Q", "name": "音乐鉴赏", "credits": 2.0},
        {"code": "ARTS6002Q", "name": "艺术导论", "credits": 2.0},
    ]

    audit = audit_student_credits(
        profile,
        member_key="A",
        nickname="甲",
        completed_courses=completed,
    )
    by_id = {r["rule_id"]: r for r in audit["rule_results"]}

    # 数学类 >= 1 门：满足
    assert by_id["math-min-one"]["status"] == "satisfied"
    # 专业基础课：3 + 4 + 3 = 10 >= 8 学分：满足
    assert by_id["foundation-min"]["status"] == "satisfied"
    assert by_id["foundation-min"]["current_value"] == 10.0
    # 外专业认证：最多 2 门（第 3 门截断 overflow_dropped=1.0）
    assert by_id["cross-major-transfer"]["status"] == "capped"
    assert by_id["cross-major-transfer"]["current_value"] == 2.0
    assert by_id["cross-major-transfer"]["overflow_dropped"] == 1.0
    # 必修+选修：10 (基础) + 6 (仅计入前 2 门外专业) = 16 / 23 -> 差 7.0 学分
    assert by_id["pro-combined-min"]["status"] == "in_progress"
    assert by_id["pro-combined-min"]["current_value"] == 16.0
    assert by_id["pro-combined-min"]["gap"] == 7.0
    # 素质课 Q：4 学分截断为 3.0，overflow_dropped=1.0
    assert by_id["quality-cap"]["status"] == "capped"
    assert by_id["quality-cap"]["current_value"] == 3.0
    assert by_id["quality-cap"]["overflow_dropped"] == 1.0
    # 专业基础课加权平均 >= 75：满足
    assert by_id["grade-policy-0854"]["status"] == "satisfied"

    # 若再考虑一门素质课 ARTS6003Q，应提示将超出 quality-cap 上限
    impact = evaluate_candidate_credit_impact(
        profile,
        audit,
        {"course_code": "ARTS6003Q", "course_name": "书法", "credits": 2.0},
    )
    assert "quality-cap" in impact["would_exceed_cap_rule_ids"]


def test_equivalents_do_not_double_count_and_substitutions_satisfy_required():
    """验证等价互斥课不重复计学分，且本科高阶替代低阶与 at_least_k_of 正确计算。"""
    custom_profile = {
        "schema_version": "1.0",
        "meta": {"id": "ustc/undergrad/test-2025", "is_abstract": False},
        "pools": {
            "core": {"label": "核心必修", "selector": {"type": "course_list", "courses": [{"code": "MATH1006", "name": "数分B1", "credits": 6.0}]}},
            "alg": {
                "label": "算法池",
                "selector": {
                    "type": "course_list",
                    "courses": [
                        {"code": "COMP6001P", "name": "算法A", "credits": 3.0},
                        {"code": "EIEN6004P", "name": "算法B", "credits": 3.0},
                    ],
                },
            },
            "hum": {"label": "人文", "selector": {"type": "dept_filter", "course_categories": ["人文"]}},
            "soc": {"label": "社科", "selector": {"type": "dept_filter", "course_categories": ["社科"]}},
        },
        "rules": [
            {"id": "req-math", "type": "require_all", "label": "数分必修", "pool": "core"},
            {"id": "alg-min", "type": "threshold", "label": "算法>=3", "pools": ["alg"], "metric": "credits", "min": 3.0},
            {
                "id": "breadth",
                "type": "at_least_k_of",
                "label": "通识至少覆盖 1 板块",
                "k": 1,
                "sub_rules": [
                    {"id": "b1", "type": "threshold", "label": "人文>=2", "pools": ["hum"], "metric": "credits", "min": 2.0},
                    {"id": "b2", "type": "threshold", "label": "社科>=2", "pools": ["soc"], "metric": "credits", "min": 2.0},
                ],
            },
        ],
        "equivalents": [["COMP6001P", "EIEN6004P"]],
        "substitutions": [{"higher": ["MATH1001"], "satisfies": "MATH1006"}],
    }

    audit = audit_student_credits(
        custom_profile,
        member_key="U",
        nickname="本科测试",
        completed_courses=[
            {"code": "MATH1001", "name": "数分A1", "credits": 6.0},
            {"code": "COMP6001P", "name": "算法A", "credits": 3.0},
            {"code": "EIEN6004P", "name": "算法B", "credits": 3.0},
            {"code": "GEN101", "name": "哲学导论", "credits": 2.0, "course_category": "人文"},
        ],
    )
    by_id = {r["rule_id"]: r for r in audit["rule_results"]}
    # 数分 A1 替代数分 B1 -> 满足核心必修
    assert by_id["req-math"]["status"] == "satisfied"
    # 等价互斥组只计 3.0 学分而不是 6.0
    assert by_id["alg-min"]["current_value"] == 3.0
    # 通识覆盖 1 个板块 -> 满足 at_least_k_of
    assert by_id["breadth"]["status"] == "satisfied"
