"""命令行工具：校验 Model 2（CatalogSnapshot & ReviewSnapshot）Schema 与样例数据。"""

from __future__ import annotations

import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.catalog_review_validator import (
    CatalogReviewValidationError,
    DEFAULT_EXAMPLES_DIR,
    validate_catalog_and_review_examples,
)


def main() -> int:
    for name in ("catalog-snapshot.schema.json", "review-snapshot.schema.json"):
        json.loads((PROJECT_ROOT / "schemas" / name).read_text(encoding="utf-8"))

    try:
        validated = validate_catalog_and_review_examples(DEFAULT_EXAMPLES_DIR)
    except CatalogReviewValidationError as exc:
        print(f"[FAIL] Model 2 校验失败: {exc}", file=sys.stderr)
        return 1

    print(f"[OK] Model 2 校验通过: {', '.join(validated)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
