"""前端生成客户端零漂移测试。"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "web"
CLIENT_PATH = WEB_ROOT / "src" / "api" / "client.ts"
NPX = shutil.which("npx") or shutil.which("npx.cmd")
OPENAPI_TYPESCRIPT = WEB_ROOT / "node_modules" / ".bin" / "openapi-typescript"

pytestmark = pytest.mark.skipif(
    NPX is None or not OPENAPI_TYPESCRIPT.exists(),
    reason="未安装 web/node_modules 或未找到 npx，跳过前端客户端生成校验",
)


def test_generated_client_matches_committed_output() -> None:
    """重新运行生成器必须与仓库内 client.ts 字节级一致。"""
    assert CLIENT_PATH.exists()
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "client.ts"
        result = subprocess.run(
            [NPX or "npx", "openapi-typescript", "../docs/api/openapi.yaml", "-o", str(output)],
            cwd=WEB_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert output.read_text(encoding="utf-8") == CLIENT_PATH.read_text(encoding="utf-8")
