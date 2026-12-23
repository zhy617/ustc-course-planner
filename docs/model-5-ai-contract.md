# Model 5：AI 顾问与自然语言解析交互契约（v1.0）

Model 5 明确 **DeepSeek（及任意 OpenAI 兼容大模型）与确定性数据库引擎之间的安全边界**：

> **核心原则**：算学分、判冲突、查资格由 **PostgreSQL + 规则引擎（Model 1–4）** 100% 确定性完成；AI 只负责两类最擅长的非结构化任务，且输出受严格 Schema 与 Grounding 校验约束。

---

## 1. Model 5A：`AIParseContract`（自然语言 → 结构化补丁）

- Schema：`schemas/ai-parse-contract.schema.json`
- 样例：`examples/ai-parse-rules.sample.json`（完整演示将人工智能与数据科学学院的自然语言规则解析为 5 条 `rule_overrides`）

### 覆盖两类低门槛录入场景
1. **`parse_rules`**：学生直接粘贴学院口头/文档规则 → AI 解析为 `proposed_rule_overrides` / `proposed_custom_rules` + `ambiguities`（待确认歧义点）。
2. **`parse_completed_courses`**：学生粘贴成绩单文本或口语描述 → AI 配合正则解析为 `proposed_completed_courses`。

### 硬性安全约束
- **`requires_user_confirmation` 恒为 `true`**：AI 解析结果只能作为界面预览草案，必须经过用户点击确认并通过 Model 1 / Model 3 本地校验器后，才允许写入 PostgreSQL。

---

## 2. Model 5B：`AIAdviceContract`（基于实测事实的选课顾问）

- Schema：`schemas/ai-advice-contract.schema.json`
- 样例：`examples/ai-advice-response.sample.json`

### 选课顾问的三组结果

服务端重算当前可见班次，按以下顺序判定，每个班次只出现一次。分组返回完整列表，展开即可查看其余班次。

| `response.groups` 字段 | 判定 | 演示样例 |
| --- | --- | --- |
| `blocked` | 任一成员明确禁报或发生硬冲突 | X01 与甲已锁课程冲突，Z01 对乙禁报 |
| `pending` | 未被排除，但缺报名依据或上课时段 | Y01 缺少乙的报名依据 |
| `available` | 所有成员资格允许，时段已知且无硬冲突 | X02 可共同选修 |

每项包含 `section_id`、`course_name`、`credits`、`rating`、`meetings_display`、`missing_schedule`、`credit_fit_summary` 和 `reason`。即使已因禁报排除，缺失时段也会单独标记。历史 v1.0 响应可省略 `groups`。

`recommendations` 只列出已确认组中的至多三个优先班次。DeepSeek 只能排序，云端返回的判定和自由文本不用于展示。没有已确认班次时不调用模型，仍返回待核实与排除原因。云端返回越界编号、空结果或超时时，保留原分组并使用本地排序。

### 防幻觉 Grounding 不变量
1. 请求体显式携带本次从 Model 4B 查出的 **`allowed_section_ids` 白名单**。
2. 后端校验器强制检查 **`recommendations[*].section_id` 必须全部落在 `allowed_section_ids` 内**（禁止 AI 编造不存在的班次号），通过后才置 `grounding_checked: true`。
3. 保留 `local_fallback` 模式：当未配置 `DEEPSEEK_API_KEY` 或离线演示时，沿用同一输出契约优雅降级为本地规则建议，前端无需任何分支适配。

---

## 3. 本地校验

```bash
python scripts/validate_ai_contracts.py
pytest tests/test_model5_ai_contract.py -v
```
