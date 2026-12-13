"""命令行工具：校验 Model 3（StudentProfile）Schema、样例及与 Model 1 规则库的跨模型引用。"""

from __future__ import annotations

import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.rule_loader import DEFAULT_RULES_DIR
from app.services.student_profile_validator import (
    DEFAULT_EXAMPLES_DIR,
    StudentProfileValidationError,
    validate_student_profile_examples,
)


def main() -> int:
    json.loads((PROJECT_ROOT / "schemas" / "student-profile.schema.json").read_text(encoding="utf-8"))

    try:
        validated = validate_student_profile_examples(DEFAULT_EXAMPLES_DIR, DEFAULT_RULES_DIR)
    except StudentProfileValidationError as exc:
        print(f"[FAIL] Model 3 校验失败: {exc}", file=sys.stderr)
        return 1

    print(f"[OK] Model 3 校验通过: {', '.join(validated)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
