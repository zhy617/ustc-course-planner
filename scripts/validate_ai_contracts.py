"""命令行工具：校验 Model 5（AIParseContract & AIAdviceContract）Schema 与防幻觉样例。"""

from __future__ import annotations

import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.ai_contract_validator import (
    AIContractValidationError,
    DEFAULT_EXAMPLES_DIR,
    validate_ai_contract_examples,
)


def main() -> int:
    for name in ("ai-parse-contract.schema.json", "ai-advice-contract.schema.json"):
        json.loads((PROJECT_ROOT / "schemas" / name).read_text(encoding="utf-8"))

    try:
        validated = validate_ai_contract_examples(DEFAULT_EXAMPLES_DIR)
    except AIContractValidationError as exc:
        print(f"[FAIL] Model 5 校验失败: {exc}", file=sys.stderr)
        return 1

    print(f"[OK] Model 5 校验通过: {', '.join(validated)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
