"""命令行工具：校验 rules/ 目录下所有社区培养方案规则模板与继承关系。"""

from __future__ import annotations

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.rule_loader import DEFAULT_RULES_DIR, RuleValidationError, validate_all_rules


def main() -> int:
    try:
        resolved = validate_all_rules(DEFAULT_RULES_DIR)
    except RuleValidationError as exc:
        print(f"[FAIL] 规则校验失败: {exc}", file=sys.stderr)
        return 1

    print(f"[OK] 共校验通过 {len(resolved)} 份规则模板（含继承展开与池引用检查）：")
    for item in resolved:
        meta = item["meta"]
        kind = "基线" if meta["is_abstract"] else "可用"
        print(
            f"  - [{kind}] {meta['id']} | {meta['title']} "
            f"(pools={len(item['pools'])}, rules={len(item['rules'])})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
