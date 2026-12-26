#!/usr/bin/env bash
# 046 默认 E2E 后端 launcher：独立数据库/输入输出，并在仓库外生成代表性包。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
# shellcheck source=lib.sh
source "$ROOT_DIR/web/e2e/lib.sh"

EVIDENCE_ROOT="$(patrolx_require_evidence_root "$ROOT_DIR")"
export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"
patrolx_require_run_lock "$ROOT_DIR"

SCENARIO="kpi046"
PORT="${PATROLX_E2E_PORT:-8013}"
case "$PORT" in
  ''|*[!0-9]*) patrolx_die "PATROLX_E2E_PORT 必须是数字：$PORT" ;;
esac
RUN_DIR="$EVIDENCE_ROOT/e2e/kpi046"
DATABASE_DIR="$RUN_DIR/database"
UPLOADS_DIR="$RUN_DIR/uploads"
OUTPUT_DIR="$RUN_DIR/output"
FIXTURE_DIR="$RUN_DIR/fixtures"
DATABASE="$DATABASE_DIR/patrolx.db"

if [ "${PATROLX_E2E_DRY_RUN:-0}" = "1" ]; then
  printf '{"scenario":"%s","port":%s,"evidence_root":"%s","run_dir":"%s","database":"%s","uploads":"%s","output":"%s","fixture":"%s","fixture_047":"%s"}\n' \
    "$SCENARIO" "$PORT" \
    "$(patrolx_json_escape "$EVIDENCE_ROOT")" \
    "$(patrolx_json_escape "$RUN_DIR")" \
    "$(patrolx_json_escape "$DATABASE")" \
    "$(patrolx_json_escape "$UPLOADS_DIR")" \
    "$(patrolx_json_escape "$OUTPUT_DIR")" \
    "$(patrolx_json_escape "$FIXTURE_DIR/KPI_046_Unit_Base_UMF_20261214.zip")" \
    "$(patrolx_json_escape "$FIXTURE_DIR/KPI_047_Task_Result_Tab_UMF_20261226.zip")"
  exit 0
fi

rm -rf "$DATABASE_DIR" "$UPLOADS_DIR" "$OUTPUT_DIR" "$FIXTURE_DIR" "$RUN_DIR/harness.json"
mkdir -p "$DATABASE_DIR" "$UPLOADS_DIR" "$OUTPUT_DIR" "$FIXTURE_DIR"

export PATROLX_SQLITE_PATH="$DATABASE"
export PATROLX_UPLOADS_DIR="$UPLOADS_DIR"
export PATROLX_OUTPUT_DIR="$OUTPUT_DIR"
export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"

VENV_PYTHON="$(patrolx_resolve_venv_python "$ROOT_DIR")"

cd "$ROOT_DIR"
"$VENV_PYTHON" -m app.cli create-default-admin --username e2e-admin --password e2e-admin-123
"$VENV_PYTHON" - <<PY
from pathlib import Path
from tests.fixtures.make_real_package import build_kpi_046_unit_base_fixture, build_kpi_047_fixture
build_kpi_046_unit_base_fixture(Path("$FIXTURE_DIR"))
build_kpi_047_fixture(Path("$FIXTURE_DIR"))
PY

cat > "$RUN_DIR/harness.json" <<JSON
{
  "scenario": "kpi046",
  "port": $PORT,
  "evidence_root": "$(patrolx_json_escape "$EVIDENCE_ROOT")",
  "run_dir": "$(patrolx_json_escape "$RUN_DIR")",
  "database": "$(patrolx_json_escape "$DATABASE")",
  "uploads": "$(patrolx_json_escape "$UPLOADS_DIR")",
  "output": "$(patrolx_json_escape "$OUTPUT_DIR")",
  "fixture": "$(patrolx_json_escape "$FIXTURE_DIR/KPI_046_Unit_Base_UMF_20261214.zip")",
  "fixture_047": "$(patrolx_json_escape "$FIXTURE_DIR/KPI_047_Task_Result_Tab_UMF_20261226.zip")",
  "started_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
JSON

exec "$VENV_PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
