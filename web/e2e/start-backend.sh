#!/usr/bin/env bash
# 公共 E2E 后端入口：默认 046；retention 独立。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
SCENARIO="${PATROLX_E2E_SCENARIO:-kpi046}"

case "$SCENARIO" in
  kpi046)
    exec bash "$ROOT_DIR/web/e2e/start-backend-046.sh"
    ;;
  retention)
    exec bash "$ROOT_DIR/web/e2e/start-backend-retention.sh"
    ;;
  *)
    echo "未知 PATROLX_E2E_SCENARIO：$SCENARIO（支持 kpi046、retention）" >&2
    exit 1
    ;;
esac
