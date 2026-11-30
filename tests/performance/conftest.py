"""KPI v7 性能探针测试夹具；全部现场均由临时目录中的合成数据构成。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.performance.kpi_v7_probe import PROBE_ENV_VAR, SyntheticKpiV7Site, write_synthetic_marker

_SELECTED_REL = "kpi/pod_metric_unit_15m_vol0.csv"
_CONTAINER_REL = "kpi/container_metric_unit_15m_vol0.csv"
_OUT_OF_SCOPE_REL = "kpi/node_metric_unit_15m_vol0.csv"
_EVIDENCE_REL = "kpi/generations/g_test/evidence/ev_test.json"
_MANIFEST_REL = "kpi/generations/g_test/manifest.json"
_CONFIG_REL = "kpi/generations/g_test/config-snapshot.json"

_CSV_HEADER = "StarTime,Metric,Value\n"


def _write_csv(path: Path, rows: tuple[tuple[str, str, str], ...]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [_CSV_HEADER]
    lines.extend(f"{star_time},{metric},{value}\n" for star_time, metric, value in rows)
    path.write_text("".join(lines), encoding="utf-8")


@pytest.fixture
def synthetic_kpi_v7_site(tmp_path: Path) -> SyntheticKpiV7Site:
    """创建包含选中、范围外、证据和配置文件的合成 KPI v7 现场。"""

    root = tmp_path / "synthetic-site"
    data_dir = root / "output" / "task"
    write_synthetic_marker(root)
    _write_csv(
        data_dir / _SELECTED_REL,
        (
            ("2026-09-18 00:00:00", "CPU", "1"),
            ("2026-09-18 00:15:00", "CPU", "2"),
        ),
    )
    _write_csv(
        data_dir / _CONTAINER_REL,
        (("2026-09-18 00:00:00", "Memory", "3"),),
    )
    _write_csv(
        data_dir / _OUT_OF_SCOPE_REL,
        (("2026-09-18 00:00:00", "CPU", "4"),),
    )
    _write_csv(
        data_dir / "kpi" / "pod_metric_unit_1440m_vol0.csv",
        (("2026-09-18 00:00:00", "CPU", "5"),),
    )
    evidence_path = data_dir / _EVIDENCE_REL
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(
        json.dumps({"synthetic": True, "points": []}, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    manifest_path = data_dir / _MANIFEST_REL
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps({"synthetic": True, "generation": "g_test"}, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    config_path = data_dir / _CONFIG_REL
    config_path.write_text(
        json.dumps({"synthetic": True, "period": "15m"}, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return SyntheticKpiV7Site(
        data_dir=data_dir,
        selected_rel=_SELECTED_REL,
        container_rel=_CONTAINER_REL,
        out_of_scope_rel=_OUT_OF_SCOPE_REL,
        evidence_rel=_EVIDENCE_REL,
        manifest_rel=_MANIFEST_REL,
        config_rel=_CONFIG_REL,
    )


@dataclass(frozen=True)
class KpiV7WorkerProbeEnv:
    """子进程探针启动环境。"""

    run_id: str
    event_log_path: Path
    config_path: Path
    bootstrap_dir: Path
    python_path: str


@pytest.fixture
def kpi_v7_worker_probe_env(
    tmp_path: Path,
    synthetic_kpi_v7_site: SyntheticKpiV7Site,
    monkeypatch: pytest.MonkeyPatch,
) -> KpiV7WorkerProbeEnv:
    """通过 ``sitecustomize`` 让子进程自动安装共享事件日志的探针。"""

    bootstrap_dir = tmp_path / "worker-bootstrap"
    bootstrap_dir.mkdir(parents=True)
    (bootstrap_dir / "sitecustomize.py").write_text(
        "import traceback\n"
        "try:\n"
        "    from tests.performance.kpi_v7_probe import install_from_environment\n"
        "    install_from_environment()\n"
        "except BaseException:\n"
        "    traceback.print_exc()\n"
        "    raise SystemExit(1) from None\n",
        encoding="utf-8",
    )
    event_log_path = tmp_path / "kpi-v7-worker-events.jsonl"
    config_path = tmp_path / "kpi-v7-worker-probe.json"
    run_id = "run-worker-test"
    config_path.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "data_dir": str(synthetic_kpi_v7_site.data_dir),
                "selected_csv_paths": [synthetic_kpi_v7_site.selected_rel],
                "event_log_path": str(event_log_path),
                "probe_id": "kpi_v7-worker-test",
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    repo_root = Path(__file__).resolve().parents[2]
    python_path = os.pathsep.join(
        part for part in (str(bootstrap_dir), str(repo_root), os.environ.get("PYTHONPATH", "")) if part
    )
    monkeypatch.setenv("PYTHONPATH", python_path)
    monkeypatch.setenv(PROBE_ENV_VAR, str(config_path))
    return KpiV7WorkerProbeEnv(
        run_id=run_id,
        event_log_path=event_log_path,
        config_path=config_path,
        bootstrap_dir=bootstrap_dir,
        python_path=python_path,
    )
