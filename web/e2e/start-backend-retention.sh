#!/usr/bin/env bash
# 留存治理场景 launcher：独立数据根、数据库与 8011 端口。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
# shellcheck source=lib.sh
source "$ROOT_DIR/web/e2e/lib.sh"

EVIDENCE_ROOT="$(patrolx_require_evidence_root "$ROOT_DIR")"
export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"
patrolx_require_run_lock "$ROOT_DIR"

SCENARIO="retention"
PORT="${PATROLX_E2E_PORT:-8011}"
case "$PORT" in
  ''|*[!0-9]*) patrolx_die "PATROLX_E2E_PORT 必须是数字：$PORT" ;;
esac
RUN_DIR="$EVIDENCE_ROOT/e2e/retention"

if [ "${PATROLX_E2E_DRY_RUN:-0}" = "1" ]; then
  printf '{"scenario":"%s","port":%s,"evidence_root":"%s","run_dir":"%s"}\n' \
    "$SCENARIO" \
    "$PORT" \
    "$(patrolx_json_escape "$EVIDENCE_ROOT")" \
    "$(patrolx_json_escape "$RUN_DIR")"
  exit 0
fi

# retention.spec.ts 通过 process.cwd()/e2e/.tmp-retention 定位现场。
E2E_DIR="$RUN_DIR/e2e/.tmp-retention"
rm -rf "$E2E_DIR"
mkdir -p "$E2E_DIR/output" "$E2E_DIR/uploads"

export PATROLX_OUTPUT_DIR="$E2E_DIR/output"
export PATROLX_UPLOADS_DIR="$E2E_DIR/uploads"
export PATROLX_SQLITE_PATH="$E2E_DIR/patrolx.db"
export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"

VENV_PYTHON="$(patrolx_resolve_venv_python "$ROOT_DIR")"

cd "$ROOT_DIR"
"$VENV_PYTHON" -m app.cli create-default-admin --username e2e-admin --password e2e-admin-123
"$VENV_PYTHON" "$ROOT_DIR/web/e2e/seed_retention.py"

exec "$VENV_PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
