"""KPI v8 性能探针。

复用 v7 的进程级观测协议，只切换探针身份与业务入口语义；观测结果
保持 fail-closed，任何计数缺失或补丁失效都必须显式失败。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from tests.performance.kpi_v7_probe import (
    COUNTER_NAMES,
    KpiV7Probe,
    ProbeObservationError,
)


class KpiV8Probe(KpiV7Probe):
    """KPI v8 读取边界探针。"""

    _probe_name = "kpi_v8"
    _counter_names = COUNTER_NAMES


def build_probe_config(
    data_dir: Path | str,
    *,
    selected_csv_paths: list[str],
    event_log_path: Path | str,
    run_id: str,
) -> dict[str, object]:
    """生成 v8 worker 探针配置；运行时后续任务可将其注入环境。"""
    return {
        "data_dir": str(data_dir),
        "selected_csv_paths": selected_csv_paths,
        "event_log_path": str(event_log_path),
        "run_id": run_id,
        "probe_id": "kpi_v8",
    }


def install_from_environment() -> KpiV8Probe | None:
    """按 v7 协议读取环境配置，但强制实例化 v8 探针身份。"""
    raw = os.environ.get("PATROLX_KPI_V8_PROBE_CONFIG")
    if not raw:
        return None
    try:
        with open(raw, encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProbeObservationError(
            "probe_config_unreadable",
            "性能探针配置不可读",
            {"path": raw, "error": str(exc)},
        ) from exc
    if not isinstance(config, dict):
        raise ProbeObservationError("probe_config_invalid", "性能探针配置必须是 JSON 对象")
    data_dir = config.get("data_dir")
    selected = config.get("selected_csv_paths")
    event_log_path = config.get("event_log_path")
    if not isinstance(data_dir, str) or not isinstance(selected, list) or not all(isinstance(x, str) for x in selected):
        raise ProbeObservationError("probe_config_invalid", "性能探针配置缺少 data_dir 或 selected_csv_paths")
    if event_log_path is not None and not isinstance(event_log_path, str):
        raise ProbeObservationError("probe_config_invalid", "event_log_path 必须是字符串")
    return KpiV8Probe(
        data_dir=data_dir,
        selected_csv_paths=selected,
        event_log_path=event_log_path,
        run_id=str(config.get("run_id") or "kpi_v8"),
        probe_id="kpi_v8",
        expected_marker_kind="kpi_v8",
    )
