#!/usr/bin/env bash
# v6 legacy E2E launcher：仅供 playwright.v6-local.config.ts 使用，承载旧 seed 与旧 fixture。
# T049A 将按 legacy-cleanup-allowlist.json 退役本文件及其旧 spec/seed。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
# shellcheck source=lib.sh
source "$ROOT_DIR/web/e2e/lib.sh"

EVIDENCE_ROOT="$(patrolx_require_evidence_root "$ROOT_DIR")"
export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"
patrolx_require_run_lock "$ROOT_DIR"

SCENARIO="v6"
PORT="${PATROLX_E2E_PORT:-8012}"
case "$PORT" in
  ''|*[!0-9]*) patrolx_die "PATROLX_E2E_PORT 必须是数字：$PORT" ;;
esac
RUN_DIR="$EVIDENCE_ROOT/e2e/v6"
E2E_DIR="$RUN_DIR/e2e/.tmp"

if [ "${PATROLX_E2E_DRY_RUN:-0}" = "1" ]; then
  printf '{"scenario":"%s","port":%s,"evidence_root":"%s","run_dir":"%s"}\n' \
    "$SCENARIO" \
    "$PORT" \
    "$(patrolx_json_escape "$EVIDENCE_ROOT")" \
    "$(patrolx_json_escape "$RUN_DIR")"
  exit 0
fi

LEGACY_TASK_ID="task-legacy-e2e"
rm -rf "$E2E_DIR"
mkdir -p "$E2E_DIR"

export PATROLX_OUTPUT_DIR="$E2E_DIR/output"
export PATROLX_UPLOADS_DIR="$E2E_DIR/uploads"
export PATROLX_SQLITE_PATH="$E2E_DIR/patrolx.db"
export PATROLX_E2E_DIR="$E2E_DIR"
export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"

VENV_PYTHON="$(patrolx_resolve_venv_python "$ROOT_DIR")"

cd "$ROOT_DIR"
"$VENV_PYTHON" -m app.cli create-default-admin --username e2e-admin --password e2e-admin-123

mkdir -p \
  "$E2E_DIR/output/$LEGACY_TASK_ID" \
  "$E2E_DIR/uploads/$LEGACY_TASK_ID"
cp "$ROOT_DIR/web/e2e/fixtures/task.json" "$E2E_DIR/output/$LEGACY_TASK_ID/task.json"
touch "$E2E_DIR/uploads/$LEGACY_TASK_ID/legacy.zip"

"$VENV_PYTHON" - <<'PYCODE'
import os
from pathlib import Path

from tests.fixtures.inventory.builder import (
    make_inventory_zip,
    make_log_supplement_zip,
    multi_device_lst_me_content,
)

# 035 执行时间口径：较晚 / 较早 / 缺失三种头部时间，均早于任务完成时间以免被判为未来时间。
LATE_TIME = "2026-03-10  12:00:00"
EARLIER_TIME = "2026-03-05  12:00:00"
LEDGER_TIME = "2026-03-08  12:00:00"
base = Path(os.environ["PATROLX_E2E_DIR"])
base.mkdir(parents=True, exist_ok=True)
make_inventory_zip(
    base / "inventory-e2e.zip",
    content=multi_device_lst_me_content(
        [
            {"device_name": "NJ-AGG-001", "network_element_type": "umf", "version": "V900R016C10SPC200"},
            {"device_name": "NJ-CSP-001", "network_element_type": "csp", "version": "V900R016C10SPC100"},
        ],
        header_time=LEDGER_TIME,
    ),
)
make_inventory_zip(
    base / "inventory-e2e-rerun.zip",
    content=multi_device_lst_me_content(
        [
            {"device_name": "NJ-AGG-001", "network_element_type": "umf", "version": "V900R016C10SPC200"},
            {"device_name": "NJ-CSP-001", "network_element_type": "csp", "version": "V900R016C10SPC100"},
        ],
        header_time=LEDGER_TIME,
    ),
)
# 删除台账用例使用独立任务与独立设备，避免与其他用例并发覆盖或删除同一台账。
make_inventory_zip(
    base / "inventory-delete-e2e.zip",
    content=multi_device_lst_me_content(
        [
            {
                "device_name": "E2E-DELETE-901",
                "network_element_type": "umf",
                "version": "V900R016C10SPC200",
            }
        ],
        header_time=LEDGER_TIME,
    ),
)
make_inventory_zip(
    base / "inventory-delete-e2e-rerun.zip",
    content=multi_device_lst_me_content(
        [
            {
                "device_name": "E2E-DELETE-901",
                "network_element_type": "umf",
                "version": "V900R016C10SPC200",
            }
        ],
        header_time=LEDGER_TIME,
    ),
)
# 设备 ID 台账校验用例使用独立包与独立设备，避免与其他用例的台账增删互相干扰。
make_inventory_zip(
    base / "device-check-e2e.zip",
    content=multi_device_lst_me_content(
        [
            {
                "device_name": "E2E-DEV-901",
                "network_element_type": "umf",
                "version": "V900R016C10SPC200",
            }
        ],
        header_time=LEDGER_TIME,
    ),
)
# 035：先上传执行时间较晚的包、再上传较早的包，设备当前版本与最近观测都不应回退。
make_inventory_zip(
    base / "inventory-e2e-time-late.zip",
    content=multi_device_lst_me_content(
        [
            {
                "device_name": "E2E-TIME-901",
                "network_element_type": "umf",
                "version": "V900R016C10SPC200",
            }
        ],
        header_time=LATE_TIME,
    ),
)
make_inventory_zip(
    base / "inventory-e2e-time-earlier.zip",
    content=multi_device_lst_me_content(
        [
            {
                "device_name": "E2E-TIME-901",
                "network_element_type": "umf",
                "version": "V900R016C10SPC090",
            }
        ],
        header_time=EARLIER_TIME,
    ),
)
# 头部无执行时间的包：观测时间回退任务完成时间并标注原因。
make_inventory_zip(
    base / "inventory-e2e-time-missing.zip",
    content=multi_device_lst_me_content(
        [
            {
                "device_name": "E2E-TIME-NONE-901",
                "network_element_type": "umf",
                "version": "V900R016C10SPC100",
            }
        ]
    ),
)
make_log_supplement_zip(base / "log-supplement-e2e.zip")
PYCODE

"$VENV_PYTHON" "$ROOT_DIR/web/e2e/seed_kpi_measurement_history.py"
"$VENV_PYTHON" "$ROOT_DIR/web/e2e/seed_kpi_v6_workbench.py"
"$VENV_PYTHON" -m app.cli create-user \
  --username e2e-viewer \
  --password e2e-viewer-123 \
  --role viewer
"$VENV_PYTHON" "$ROOT_DIR/web/e2e/seed_home_task.py"
"$VENV_PYTHON" "$ROOT_DIR/web/e2e/seed_alarm_flapping.py"
"$VENV_PYTHON" "$ROOT_DIR/web/e2e/seed_alarm_active_recurrence.py"

exec "$VENV_PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
