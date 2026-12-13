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
