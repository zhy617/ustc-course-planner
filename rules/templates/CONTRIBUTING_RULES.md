# 贡献你所在专业的培养方案规则（3 分钟 PR 指南）

本仓库希望让中科大**所有学院、本/硕/博各专业**的同学都能直接复用并共享学分认定规则。只需提交一个 JSON 文件即可为同专业同学造福！

## 1. 文件放哪里

- **全校公共基线**（供多个专业继承）：`rules/ustc/shared/<name>.json`
- **本科专业**：`rules/ustc/undergrad/<college>/<major>-<cohort>.json`
- **研究生专业**：`rules/ustc/grad/<discipline_code>/<major>-<year>.json`

> 约定：`meta.id` 应与 `rules/` 下的相对路径（去掉 `.json`）保持一致，例如 `ustc/grad/0854/085410-ai-2025`。

## 2. 快速起草步骤

1. 复制对应模板：
   - 本科生复制 [`starter-undergrad.json`](starter-undergrad.json)
   - 研究生复制 [`starter-grad.json`](starter-grad.json)
2. 尽量通过 `"extends"` 复用已有的公共基线（支持填单个 ID 或数组），只补充本专业独有的课程池（`pools`）、专属规则（`rules`）或微调项（`rule_overrides`）。
3. 在 `meta.source` 中注明培养方案版本与核对日期，方便后续同学核查更新。

## 3. 提交前本地校验

运行校验脚本与规则测试，确认继承展开、池引用和规则字段全部合法：

```bash
python scripts/validate_rules.py
pytest tests/test_rule_templates.py -v
```

全部通过后即可提 Pull Request！
