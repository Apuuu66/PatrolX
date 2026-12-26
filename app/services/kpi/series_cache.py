"""KPI 只读序列缓存；以规则版本和结果生成时间绑定失效。"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

_ModelT = TypeVar("_ModelT", bound=BaseModel)


def result_version(rule_version: str, generated_at: str) -> str:
    return f"{rule_version}@{generated_at}"


def _cache_dir(task_dir: Path, unit_code: str) -> Path:
    return task_dir / "kpi" / "cache" / unit_code


def cache_path(task_dir: Path, unit_code: str, kind: str, key: str) -> Path:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return _cache_dir(task_dir, unit_code) / f"{kind}-{digest}.json"


def load_cached(path: Path, version: str, model: type[_ModelT]) -> _ModelT | None:
    """读取缓存；版本不符或损坏时返回 None 并删除坏文件。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("result_version") != version:
            path.unlink(missing_ok=True)
            return None
        return model.model_validate(payload["payload"])
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        path.unlink(missing_ok=True)
        return None


def write_cached(path: Path, version: str, payload: BaseModel) -> None:
    """原子写缓存；评估器重跑会先清空该目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(
            json.dumps({"result_version": version, "payload": payload.model_dump(mode="json")}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


__all__ = ["cache_path", "load_cached", "write_cached", "result_version"]
