"""测试共享的静态 OpenAPI 加载器。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_CONTRACT_PATH = Path(__file__).resolve().parents[1] / "docs" / "api" / "openapi.yaml"


@lru_cache(maxsize=1)
def load_openapi() -> dict[str, Any]:
    """加载一次静态契约；文档内容为只读输入。"""
    return yaml.safe_load(_CONTRACT_PATH.read_text(encoding="utf-8"))
