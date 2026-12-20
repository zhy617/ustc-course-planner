"""通用培养方案学分审计与候选课程缺口贡献计算引擎（零数据库依赖，衔接 Model 1 & Model 3）。"""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any


def apply_member_rule_customizations(
    resolved_profile: dict[str, Any],
    rule_overrides: list[dict[str, Any]] | None = None,
    custom_rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """在已展开的社区规则模板基础上，叠加学生个人的 rule_overrides 与 custom_rules。"""
    effective = deepcopy(resolved_profile)
    rules: list[dict[str, Any]] = list(effective.get("rules") or [])

    for ov in rule_overrides or []:
        tid = ov.get("id") or ov.get("rule_id")
        if not tid:
            continue
        if ov.get("disabled") is True:
            rules = [r for r in rules if r["id"] != tid]
            continue
        matched = next((r for r in rules if r["id"] == tid), None)
        if matched is not None:
            # 档案用 id/min/max，工作台用 rule_id/min_credits 等带单位的字段。
            if "id" not in ov:
                for bound in ("min", "max"):
                    field = f"{bound}_{matched.get('metric')}"
                    if field in ov:
                        matched[bound] = ov[field]
                continue
            for k, v in ov.items():
                if k in ("id", "disabled"):
                    continue
                matched[k] = deepcopy(v)

    for cr in custom_rules or []:
        if not isinstance(cr, dict) or not cr.get("id"):
            continue
        existing_idx = next((i for i, r in enumerate(rules) if r["id"] == cr["id"]), None)
        if existing_idx is not None:
            rules[existing_idx] = deepcopy(cr)
        else:
            rules.append(deepcopy(cr))

    effective["rules"] = rules
    return effective


def _match_course_to_pools(
    course: dict[str, Any],
    pools: dict[str, Any],
    substitutions: list[dict[str, Any]],
    course_overrides: dict[str, Any],
) -> tuple[list[str], float, str]:
    """判定单门课程命中哪些课程池，同时返回有效学分与审批状态。"""
    code = (course.get("code") or course.get("course_code") or "").strip()
    name = (course.get("name") or course.get("course_name") or "").strip()
    override = course_overrides.get(code) or {}

    eff_credits = float(override["credits"]) if override.get("credits") is not None else float(course.get("credits") or 0.0)
    approval_status = override.get("approval_status") or "not_required"
    tags = set(course.get("tags") or []) | set(override.get("tags") or [])

    # 单向高阶替代低阶：若本课在 higher 中，则同时视作满足 satisfies 课程号
    satisfied_codes = {code} if code else set()
    for sub in substitutions:
        if code and code in (sub.get("higher") or []):
            satisfied_codes.add(sub["satisfies"])

    matched_pools: list[str] = []
    if override.get("target_pool") and override["target_pool"] in pools:
        matched_pools.append(override["target_pool"])

    for pool_key, pool_def in pools.items():
        if pool_key in matched_pools:
            continue
        sel = pool_def.get("selector") or {}
        stype = sel.get("type")

        if stype == "course_list":
            for item in sel.get("courses") or []:
                item_code = item.get("code")
                item_aliases = set(item.get("aliases") or [])
                if item_code and (item_code in satisfied_codes or bool(satisfied_codes & item_aliases)):
                    matched_pools.append(pool_key)
                    break
                if item_code is None and name and item.get("name") == name:
                    matched_pools.append(pool_key)
                    break
        elif stype == "code_regex":
            pattern = sel.get("pattern") or ""
            if code and pattern and re.search(pattern, code):
                matched_pools.append(pool_key)
        elif stype == "manual_tag":
            if sel.get("tag") in tags:
                matched_pools.append(pool_key)
        elif stype == "dept_filter":
            depts = set(sel.get("departments") or [])
            cats = set(sel.get("course_categories") or [])
            edu = sel.get("education")
            dept_ok = (not depts) or (course.get("department") in depts)
            cat_ok = (not cats) or (course.get("course_category") in cats)
            edu_ok = (not edu) or (edu == "both") or (course.get("education_level") == edu)
            if (depts or cats or edu) and dept_ok and cat_ok and edu_ok:
                matched_pools.append(pool_key)

    return matched_pools, eff_credits, approval_status


def _deduplicate_equivalents(
    courses: list[dict[str, Any]],
    equivalents: list[list[str]],
) -> list[dict[str, Any]]:
    """等价互斥课程组去重：同一等价组内只保留学分最高（或先出现）的一门，防止重复计学分。"""
    if not equivalents:
        return courses

    code_to_group: dict[str, int] = {}
    for g_idx, grp in enumerate(equivalents):
        for c in grp:
            code_to_group[c] = g_idx

    best_by_group: dict[int, dict[str, Any]] = {}
    result: list[dict[str, Any]] = []
    for c in courses:
        code = c.get("code") or c.get("course_code") or ""
        if code not in code_to_group:
            result.append(c)
            continue
        gid = code_to_group[code]
        prev = best_by_group.get(gid)
        if prev is None or float(c.get("credits") or 0) > float(prev.get("credits") or 0):
            best_by_group[gid] = c

    result.extend(best_by_group.values())
    return result


def audit_student_credits(
    resolved_profile: dict[str, Any],
    *,
    member_key: str,
    nickname: str,
    completed_courses: list[dict[str, Any]],
    completed_milestones: list[dict[str, Any]] | None = None,
    rule_overrides: list[dict[str, Any]] | None = None,
    custom_rules: list[dict[str, Any]] | None = None,
    course_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """根据 Model 1 规则模板与 Model 3 已修记录，输出确定性学分审计报告（含上限截断与缺口池）。"""
    effective = apply_member_rule_customizations(resolved_profile, rule_overrides, custom_rules)
    pools = effective.get("pools") or {}
    rules = effective.get("rules") or []
    equivalents = effective.get("equivalents") or []
    substitutions = effective.get("substitutions") or []
    c_overrides = course_overrides or {}

    # 仅统计已通过或进行中的课程（且等价组去重）
    active_courses = [
        c for c in completed_courses if c.get("passed", True) and c.get("status", "completed") in ("completed", "in_progress", "waived")
    ]
    dedup_courses = _deduplicate_equivalents(active_courses, equivalents)

    # 1. 将每门已修课程归入其直接命中的池
    pool_entries: dict[str, list[dict[str, Any]]] = {k: [] for k in pools}
    pending_approval_courses: list[str] = []

    for c in dedup_courses:
        code = c.get("code") or c.get("course_code") or ""
        matched_pools, eff_credits, approval = _match_course_to_pools(c, pools, substitutions, c_overrides)
        if approval == "pending_advisor" and code:
            pending_approval_courses.append(code)
        entry = {
            "code": code,
            "name": c.get("name") or c.get("course_name"),
            "credits": eff_credits,
            "score": c.get("score"),
            "approval_status": approval,
            "direct_pools": matched_pools,
        }
        for pk in matched_pools:
            pool_entries.setdefault(pk, []).append(entry)

    # 加入已完成的必修环节（milestone_list）
    milestone_map = {m["code"]: m for m in (completed_milestones or []) if m.get("code")}
    for pool_key, pool_def in pools.items():
        sel = pool_def.get("selector") or {}
        if sel.get("type") != "milestone_list":
            continue
        for item in sel.get("items") or []:
            rec = milestone_map.get(item["code"])
            if rec and (rec.get("status") == "completed" or (rec.get("credits_earned") or 0) > 0):
                earned = float(rec["credits_earned"]) if rec.get("credits_earned") is not None else float(item["credits"])
                pool_entries.setdefault(pool_key, []).append(
                    {
                        "code": item["code"],
                        "name": item["name"],
                        "credits": earned,
                        "score": None,
                        "approval_status": "not_required",
                        "direct_pools": [pool_key],
                    }
                )

    # 2. 先执行 cap_transfer 规则（将源池按上限折算汇入目标池，记录截断量 overflow_dropped）
    transferred_to_pool: dict[str, list[dict[str, Any]]] = {}
    cap_results_by_id: dict[str, dict[str, Any]] = {}

    for rule in rules:
        if rule["type"] != "cap_transfer":
            continue
        src_key = rule["source_pool"]
        tgt_key = rule["target_pool"]
        metric = rule["metric"]
        max_cap = rule.get("max")
        src_items = pool_entries.get(src_key, [])

        raw_total = sum(it["credits"] for it in src_items) if metric == "credits" else float(len(src_items))
        kept_entries: list[dict[str, Any]] = []
        counted_so_far = 0.0
        overflow_dropped = 0.0

        for it in src_items:
            unit = it["credits"] if metric == "credits" else 1.0
            if max_cap is None:
                kept_entries.append({**it, "counted_credits": it["credits"], "source_pool": src_key})
                counted_so_far += unit
            else:
                remaining = max(0.0, float(max_cap) - counted_so_far)
                if remaining <= 0:
                    overflow_dropped += unit
                elif unit <= remaining:
                    kept_entries.append({**it, "counted_credits": it["credits"], "source_pool": src_key})
                    counted_so_far += unit
                else:
                    # 仅按剩余学分上限截断计入（例如素质课已修 2 学分、再修 2 学分 -> 仅计 1 学分）
                    kept_credits = remaining if metric == "credits" else 0.0
                    if kept_credits > 0:
                        kept_entries.append({**it, "counted_credits": kept_credits, "source_pool": src_key})
                        counted_so_far += kept_credits
                    overflow_dropped += unit - kept_credits

        transferred_to_pool.setdefault(tgt_key, []).extend(kept_entries)

        if max_cap is not None and raw_total >= float(max_cap):
            st = "capped"
        elif any(it["approval_status"] == "pending_advisor" for it in kept_entries) or (
            rule.get("requires_approval") and kept_entries and any(it["approval_status"] != "approved" for it in kept_entries)
        ):
            st = "pending_approval"
        else:
            st = "in_progress"

        cap_results_by_id[rule["id"]] = {
            "rule_id": rule["id"],
            "rule_type": "cap_transfer",
            "label": rule["label"],
            "status": st,
            "metric": metric,
            "current_value": round(counted_so_far, 2),
            "min_required": None,
            "max_allowed": float(max_cap) if max_cap is not None else None,
            "gap": None,
            "overflow_dropped": round(overflow_dropped, 2),
            "matched_courses": [
                {
                    "code": it["code"],
                    "name": it["name"],
                    "source_pool": src_key,
                    "counted_value": round(it["counted_credits"] if metric == "credits" else 1.0, 2),
                    "approval_status": it["approval_status"],
                }
                for it in kept_entries
            ],
            "note": rule.get("note"),
        }

    def _collect_unique_for_pools(target_pool_keys: list[str]) -> list[dict[str, Any]]:
        """汇总多个池（含 cap_transfer 汇入项）并按课程号去重，避免跨池重复计分。"""
        by_code: dict[str, dict[str, Any]] = {}
        for pk in target_pool_keys:
            for it in pool_entries.get(pk, []):
                by_code.setdefault(it["code"], {**it, "counted_credits": it["credits"], "source_pool": pk})
            for it in transferred_to_pool.get(pk, []):
                by_code.setdefault(it["code"], it)
        return list(by_code.values())

    def _eval_single_rule(rule: dict[str, Any]) -> dict[str, Any]:
        rid = rule["id"]
        rtype = rule["type"]

        if rtype == "cap_transfer":
            return cap_results_by_id[rid]

        if rtype == "require_all":
            required_codes: list[str] = []
            if rule.get("codes"):
                required_codes = list(rule["codes"])
            elif rule.get("pool") and rule["pool"] in pools:
                sel = pools[rule["pool"]].get("selector") or {}
                required_codes = [c["code"] for c in (sel.get("courses") or []) if c.get("code")]

            done_codes = {c.get("code") or c.get("course_code") for c in dedup_courses}
            # 处理高阶替低阶
            for sub in substitutions:
                if any(h in done_codes for h in (sub.get("higher") or [])):
                    done_codes.add(sub["satisfies"])

            matched_codes = [rc for rc in required_codes if rc in done_codes]
            missing = [rc for rc in required_codes if rc not in done_codes]
            st = "satisfied" if not missing else "in_progress"
            return {
                "rule_id": rid,
                "rule_type": rtype,
                "label": rule["label"],
                "status": st,
                "metric": "courses",
                "current_value": float(len(matched_codes)),
                "min_required": float(len(required_codes)),
                "max_allowed": None,
                "gap": float(len(missing)),
                "overflow_dropped": 0.0,
                "matched_courses": [
                    {"code": c, "name": None, "source_pool": rule.get("pool"), "counted_value": 1.0, "approval_status": "not_required"}
                    for c in matched_codes
                ],
                "note": f"尚缺必修：{', '.join(missing)}" if missing else "必修课已全部完成",
            }

        if rtype == "threshold":
            items = _collect_unique_for_pools(rule["pools"])
            metric = rule["metric"]
            val = sum(it["counted_credits"] for it in items) if metric == "credits" else float(len(items))
            min_req = float(rule["min"]) if rule.get("min") is not None else None
            max_allow = float(rule["max"]) if rule.get("max") is not None else None

            if max_allow is not None and val > max_allow:
                st = "violated"
                gap = 0.0
            elif min_req is not None and val < min_req:
                st = "in_progress"
                gap = round(min_req - val, 2)
            else:
                st = "satisfied"
                gap = 0.0

            return {
                "rule_id": rid,
                "rule_type": rtype,
                "label": rule["label"],
                "status": st,
                "metric": metric,
                "current_value": round(val, 2),
                "min_required": min_req,
                "max_allowed": max_allow,
                "gap": gap,
                "overflow_dropped": 0.0,
                "matched_courses": [
                    {
                        "code": it["code"],
                        "name": it["name"],
                        "source_pool": it.get("source_pool"),
                        "counted_value": round(it["counted_credits"] if metric == "credits" else 1.0, 2),
                        "approval_status": it["approval_status"],
                    }
                    for it in items
                ],
                "note": rule.get("note"),
            }

        if rtype == "at_least_k_of":
            sub_res = [_eval_single_rule(sr) for sr in rule["sub_rules"]]
            k = int(rule["k"])
            sat_count = sum(1 for sr in sub_res if sr["status"] == "satisfied")
            st = "satisfied" if sat_count >= k else "in_progress"
            return {
                "rule_id": rid,
                "rule_type": rtype,
                "label": rule["label"],
                "status": st,
                "metric": "sub_rules",
                "current_value": float(sat_count),
                "min_required": float(k),
                "max_allowed": None,
                "gap": float(max(0, k - sat_count)),
                "overflow_dropped": 0.0,
                "matched_courses": [],
                "note": f"已满足 {sat_count} / {k} 项子要求",
            }

        if rtype == "grade_policy":
            avg_pools = rule.get("weighted_avg_pools") or []
            items = _collect_unique_for_pools(avg_pools)
            scored = [it for it in items if it.get("score") is not None and it["counted_credits"] > 0]
            if scored:
                total_w = sum(it["counted_credits"] for it in scored)
                w_avg = round(sum(float(it["score"]) * it["counted_credits"] for it in scored) / total_w, 2)
            else:
                w_avg = 0.0

            min_w = float(rule["min_weighted_avg"]) if rule.get("min_weighted_avg") is not None else None
            min_single = float(rule["min_course_score"]) if rule.get("min_course_score") is not None else None
            single_fail = bool(min_single is not None and any(float(it["score"]) < min_single for it in scored))

            if not scored:
                st = "in_progress"
            elif single_fail or (min_w is not None and w_avg < min_w):
                st = "violated"
            else:
                st = "satisfied"

            return {
                "rule_id": rid,
                "rule_type": rtype,
                "label": rule["label"],
                "status": st,
                "metric": "score",
                "current_value": w_avg,
                "min_required": min_w,
                "max_allowed": None,
                "gap": round(max(0.0, (min_w or 0.0) - w_avg), 2) if scored and min_w is not None else None,
                "overflow_dropped": 0.0,
                "matched_courses": [],
                "note": f"当前加权均分 {w_avg:.1f}" if scored else "尚无已出分专业基础课",
            }

        return {
            "rule_id": rid,
            "rule_type": rtype,
            "label": rule.get("label", rid),
            "status": "in_progress",
            "metric": "credits",
            "current_value": 0.0,
            "min_required": None,
            "max_allowed": None,
            "gap": None,
            "overflow_dropped": 0.0,
            "matched_courses": [],
            "note": None,
        }

    rule_results = [_eval_single_rule(r) for r in rules]

    # 计算推荐补修的缺口池
    recommended_fill_pools: list[str] = []
    for r, res in zip(rules, rule_results):
        if res["status"] == "in_progress":
            if r["type"] == "threshold":
                for pk in r["pools"]:
                    if pk in pools and pk not in recommended_fill_pools:
                        recommended_fill_pools.append(pk)
            elif r["type"] == "require_all" and r.get("pool") and r["pool"] not in recommended_fill_pools:
                recommended_fill_pools.append(r["pool"])

    # 汇总学分
    course_total_res = next((r for r in rule_results if r["rule_id"] == "course-total-min"), None)
    grand_total_res = next((r for r in rule_results if r["rule_id"] == "grand-total-min"), None)
    grade_res = next((r for r in rule_results if r["rule_type"] == "grade_policy"), None)

    earned_course_credits = (
        course_total_res["current_value"]
        if course_total_res is not None
        else round(sum(float(c.get("credits") or 0) for c in dedup_courses), 2)
    )
    earned_total_credits = (
        grand_total_res["current_value"] if grand_total_res is not None else earned_course_credits
    )
    satisfied_count = sum(1 for r in rule_results if r["status"] == "satisfied")
    has_violation = any(r["status"] == "violated" for r in rule_results)
    # 排除无最低门槛的 cap_transfer 后，判断是否全部满足
    mandatory_rules = [r for r in rule_results if r["rule_type"] != "cap_transfer"]
    all_mandatory_done = bool(mandatory_rules) and all(r["status"] == "satisfied" for r in mandatory_rules)
    overall = "warning" if has_violation else ("satisfied" if all_mandatory_done else "in_progress")

    return {
        "schema_version": "1.0",
        "member_key": member_key,
        "nickname": nickname,
        "rule_template_id": effective.get("meta", {}).get("id"),
        "overall_status": overall,
        "summary": {
            "earned_course_credits": earned_course_credits,
            "earned_total_credits": earned_total_credits,
            "required_course_credits": course_total_res["min_required"] if course_total_res else None,
            "required_total_credits": grand_total_res["min_required"] if grand_total_res else None,
            "satisfied_rules_count": satisfied_count,
            "total_rules_count": len(rule_results),
            "weighted_avg_foundation": grade_res["current_value"] if (grade_res and grade_res["current_value"] > 0) else None,
        },
        "rule_results": rule_results,
        "recommended_fill_pools": recommended_fill_pools,
        "pending_approval_courses": sorted(set(pending_approval_courses)),
    }


def evaluate_candidate_credit_impact(
    resolved_profile: dict[str, Any] | None,
    audit_result: dict[str, Any] | None,
    course_info: dict[str, Any],
    *,
    rule_overrides: list[dict[str, Any]] | None = None,
    custom_rules: list[dict[str, Any]] | None = None,
    course_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """判定某候选班次对单个成员的学分归属、可填补的缺口规则以及上限预警。"""
    if not resolved_profile:
        return {
            "matched_pools": [],
            "fills_rule_ids": [],
            "would_exceed_cap_rule_ids": [],
            "effective_credits": float(course_info.get("credits") or 0.0),
            "credit_module": None,
            "credit_label": "未绑定培养方案模板（待核实）",
            "approval_required": False,
        }

    effective = apply_member_rule_customizations(resolved_profile, rule_overrides, custom_rules)
    pools = effective.get("pools") or {}
    rules = effective.get("rules") or []
    substitutions = effective.get("substitutions") or []
    c_overrides = course_overrides or {}

    matched_pools, eff_credits, approval = _match_course_to_pools(course_info, pools, substitutions, c_overrides)

    # 检查 cap_transfer：若命中某源池，计算汇入目标池与是否触及上限
    audit_by_id = {r["rule_id"]: r for r in (audit_result or {}).get("rule_results", [])}
    expanded_pools = set(matched_pools)
    would_exceed_caps: list[str] = []
    approval_required = approval == "pending_advisor"

    for rule in rules:
        if rule["type"] != "cap_transfer":
            continue
        if rule["source_pool"] in matched_pools:
            expanded_pools.add(rule["target_pool"])
            if rule.get("requires_approval") and approval != "approved":
                approval_required = True
            cap_val = rule.get("max")
            if cap_val is not None:
                cur = (audit_by_id.get(rule["id"]) or {}).get("current_value", 0.0)
                add = eff_credits if rule["metric"] == "credits" else 1.0
                if cur + add > float(cap_val):
                    would_exceed_caps.append(rule["id"])

    # 查找本课能填补哪些当前仍处于 in_progress 的规则
    fills_rule_ids: list[str] = []
    for rule in rules:
        res = audit_by_id.get(rule["id"])
        if res and res["status"] != "in_progress":
            continue
        if rule["type"] == "threshold" and (expanded_pools & set(rule.get("pools") or [])):
            fills_rule_ids.append(rule["id"])
        elif rule["type"] == "require_all":
            if rule.get("pool") in expanded_pools or course_info.get("course_code") in (rule.get("codes") or []):
                fills_rule_ids.append(rule["id"])

    # 生成人类可读的学分归类标签
    if matched_pools:
        primary_key = matched_pools[0]
        primary_label = pools.get(primary_key, {}).get("label") or primary_key
        if would_exceed_caps:
            credit_label = f"{primary_label}（注意：将超出认证上限）"
        elif approval_required:
            credit_label = f"{primary_label}（需导师签字认证）"
        else:
            credit_label = primary_label
        credit_module: str | None = primary_label
    else:
        credit_module = None
        credit_label = "非本方案列表课程（可手动标为跨专业选修）"

    return {
        "matched_pools": matched_pools,
        "fills_rule_ids": fills_rule_ids,
        "would_exceed_cap_rule_ids": would_exceed_caps,
        "effective_credits": eff_credits,
        "credit_module": credit_module,
        "credit_label": credit_label,
        "approval_required": approval_required,
    }
