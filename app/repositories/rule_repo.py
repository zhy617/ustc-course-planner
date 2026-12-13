"""Model 1 培养方案规则模板（rule_templates / rule_pools / rule_constraints）纯 SQL 访问层。"""

from __future__ import annotations

from typing import Any

import psycopg


def list_rule_templates(
    conn: psycopg.Connection,
    *,
    include_abstract: bool = False,
) -> list[dict[str, Any]]:
    """查询数据库内已加载的规则模板清单。"""
    where_clause = "" if include_abstract else "WHERE is_abstract = FALSE"
    sql = f"""
        SELECT
            template_id,
            school,
            degree_level,
            college,
            category_code,
            major_code,
            major_name,
            track,
            title,
            cohort_years,
            extends,
            is_abstract,
            equivalents,
            substitutions,
            meta,
            source_id,
            updated_at
        FROM rule_templates
        {where_clause}
        ORDER BY degree_level, category_code NULLS LAST, major_code NULLS LAST, template_id;
    """
    with conn.cursor() as cur:
        cur.execute(sql)
        return [dict(r) for r in cur.fetchall()]


def get_rule_template_bundle(
    conn: psycopg.Connection,
    template_id: str,
) -> dict[str, Any] | None:
    """读取单个规则模板及其在库中展开后的 pools 与 constraints。"""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM rule_templates WHERE template_id = %s;", (template_id,))
        tpl = cur.fetchone()
        if tpl is None:
            return None

        cur.execute(
            """
            SELECT pool_key, label, selector_type, selector_config, note
            FROM rule_pools
            WHERE template_id = %s
            ORDER BY pool_id ASC;
            """,
            (template_id,),
        )
        pools = {
            row["pool_key"]: {
                "label": row["label"],
                "selector": row["selector_config"],
                "note": row["note"],
            }
            for row in cur.fetchall()
        }

        cur.execute(
            """
            SELECT rule_key, rule_type, label, target_pools, source_pool,
                   target_transfer_pool, metric, min_val, max_val,
                   requires_approval, rule_config
            FROM rule_constraints
            WHERE template_id = %s
            ORDER BY constraint_id ASC;
            """,
            (template_id,),
        )
        rules: list[dict[str, Any]] = []
        for row in cur.fetchall():
            cfg = dict(row["rule_config"] or {})
            cfg.setdefault("id", row["rule_key"])
            cfg.setdefault("type", row["rule_type"])
            cfg.setdefault("label", row["label"])
            if row["rule_type"] == "threshold":
                cfg["pools"] = list(row["target_pools"] or [])
                cfg["metric"] = row["metric"]
                cfg["min"] = float(row["min_val"]) if row["min_val"] is not None else None
                cfg["max"] = float(row["max_val"]) if row["max_val"] is not None else None
            elif row["rule_type"] == "cap_transfer":
                cfg["source_pool"] = row["source_pool"]
                cfg["target_pool"] = row["target_transfer_pool"]
                cfg["metric"] = row["metric"]
                cfg["max"] = float(row["max_val"]) if row["max_val"] is not None else None
                cfg["requires_approval"] = bool(row["requires_approval"])
            rules.append(cfg)

    meta = dict(tpl["meta"] or {})
    meta.update(
        {
            "id": tpl["template_id"],
            "school": tpl["school"],
            "degree_level": tpl["degree_level"],
            "college": tpl["college"],
            "category_code": tpl["category_code"],
            "major_code": tpl["major_code"],
            "major_name": tpl["major_name"],
            "track": tpl["track"],
            "title": tpl["title"],
            "cohort_years": list(tpl["cohort_years"] or []),
            "is_abstract": bool(tpl["is_abstract"]),
        }
    )
    return {
        "schema_version": "1.0",
        "meta": meta,
        "resolved_extends": list(tpl["extends"] or []),
        "pools": pools,
        "rules": rules,
        "equivalents": list(tpl["equivalents"] or []),
        "substitutions": list(tpl["substitutions"] or []),
    }
