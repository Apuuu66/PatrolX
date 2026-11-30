#!/usr/bin/env bash
# v7 默认 E2E 后端 launcher：独立 database/port/uploads/output，全部落在仓库外 evidence root。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
# shellcheck source=lib.sh
source "$ROOT_DIR/web/e2e/lib.sh"

EVIDENCE_ROOT="$(patrolx_require_evidence_root "$ROOT_DIR")"
export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"
patrolx_require_run_lock "$ROOT_DIR"

SCENARIO="v7"
PORT="${PATROLX_E2E_PORT:-8013}"
case "$PORT" in
  ''|*[!0-9]*) patrolx_die "PATROLX_E2E_PORT 必须是数字：$PORT" ;;
esac
RUN_DIR="$EVIDENCE_ROOT/e2e/v7"
DATABASE_DIR="$RUN_DIR/database"
UPLOADS_DIR="$RUN_DIR/uploads"
OUTPUT_DIR="$RUN_DIR/output"
DATABASE="$DATABASE_DIR/patrolx.db"

if [ "${PATROLX_E2E_DRY_RUN:-0}" = "1" ]; then
  printf '{"scenario":"%s","port":%s,"evidence_root":"%s","run_dir":"%s","database":"%s","uploads":"%s","output":"%s"}\n' \
    "$SCENARIO" \
    "$PORT" \
    "$(patrolx_json_escape "$EVIDENCE_ROOT")" \
    "$(patrolx_json_escape "$RUN_DIR")" \
    "$(patrolx_json_escape "$DATABASE")" \
    "$(patrolx_json_escape "$UPLOADS_DIR")" \
    "$(patrolx_json_escape "$OUTPUT_DIR")"
  exit 0
fi

# 只清理后端私有产物，避免误删 Playwright 已创建的 test-results/report。
rm -rf "$DATABASE_DIR" "$UPLOADS_DIR" "$OUTPUT_DIR" "$RUN_DIR/harness.json"
mkdir -p "$DATABASE_DIR" "$UPLOADS_DIR" "$OUTPUT_DIR"

export PATROLX_SQLITE_PATH="$DATABASE"
export PATROLX_UPLOADS_DIR="$UPLOADS_DIR"
export PATROLX_OUTPUT_DIR="$OUTPUT_DIR"
export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"

VENV_PYTHON="$(patrolx_resolve_venv_python "$ROOT_DIR")"

cd "$ROOT_DIR"
"$VENV_PYTHON" -m app.cli create-default-admin --username e2e-admin --password e2e-admin-123
"$VENV_PYTHON" -m app.cli create-user --username e2e-viewer --password e2e-viewer-123 --role viewer

cat > "$RUN_DIR/harness.json" <<JSON
{
  "scenario": "v7",
  "port": $PORT,
  "evidence_root": "$(patrolx_json_escape "$EVIDENCE_ROOT")",
  "run_dir": "$(patrolx_json_escape "$RUN_DIR")",
  "database": "$(patrolx_json_escape "$DATABASE")",
  "uploads": "$(patrolx_json_escape "$UPLOADS_DIR")",
  "output": "$(patrolx_json_escape "$OUTPUT_DIR")",
  "started_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
JSON

exec "$VENV_PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
