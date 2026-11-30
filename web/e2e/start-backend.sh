#!/usr/bin/env bash
# 公共 E2E 后端入口：默认 v7；retention 独立；v6 明确走 legacy script。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
SCENARIO="${PATROLX_E2E_SCENARIO:-v7}"

case "$SCENARIO" in
  v7)
    exec bash "$ROOT_DIR/web/e2e/start-backend-v7.sh"
    ;;
  retention)
    exec bash "$ROOT_DIR/web/e2e/start-backend-retention.sh"
    ;;
  v6)
    echo "v6 legacy 场景已从公共 launcher 移除；请使用 npm run e2e:v6（playwright.v6-local.config.ts）。" >&2
    exit 1
    ;;
  *)
    echo "未知 PATROLX_E2E_SCENARIO：$SCENARIO（支持 v7、retention）" >&2
    exit 1
    ;;
esac
