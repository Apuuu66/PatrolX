# 044 KPI 基础指标管理重构 Quickstart（规划冻结版）

> **状态**：规划验收文档；不代表实现已完成。
>
> **权威来源**：`spec.md`、`plan.md`、`research.md`、`data-model.md`、`contracts/kpi-v7-api.md`、`contracts/task-result-files.md`、`tasks.md`、`tdd-ledger.md`、`sc-coverage-matrix.md`。发生冲突时先回到 Speckit review，不在实现 worktree 中自行解释。

## 0. 冻结边界

- KPI 管理、结果和证据的 HTTP 路径统一为 `/api/v7/kpi/...`。不得回退到旧 KPI 接口，不得代理、双读或按错误状态降级。
- `/api/v2/tasks/{task_id}` 只允许用于普通任务状态和元数据轮询；它不是 KPI 结果读取接口。KPI summary、metrics 和 evidence 必须走 `/api/v7/kpi/tasks/...`。
- 旧 v2/v5/v6 KPI 表和 API 不迁移、不回填、不双读、不双写；旧 API 不保留兼容层，旧任务只能显式重建为新格式。旧 API 的精确退役统计见第 10 节，必须按操作级 manifest 验收。
- 长期数据库只保存 v7 配置资产和既有长期业务资产。任务 KPI 结果、日聚合、原始点与 evidence 只保存在 `output/<task_id>/kpi/`。
- 只处理 Pod Metric Unit 与 Container Metric Unit。有效点必须满足 `Reliability == "Reliable"` 且 `Cause.strip() == ""`。
- 统计窗口为任务最新有效 `StarTime` 所在 `Asia/Shanghai` 自然日及前两日；只读分卷 `0`；周期按 `15m → 30m → 60m → 5m` 选择，排除 `1440m`。
- CPU 当天最大值严格大于冻结基线才需处理；成功率当天最低值低于 `100%` 才需处理；失败数当天合计大于 `0` 才需处理；内存只展示趋势，不建基线。
- 读取边界固定为：summary 只读 `current.json + summary.json`；metrics 只读 `current.json + result.json`；evidence 读取 `current.json + result.json + manifest.json + 单个目标 evidence`。首屏不读 manifest、config-snapshot、evidence、CSV 或原始点。
- 清理只删除 `output/<task_id>/kpi/`，不得删除整个 `output/<task_id>/`、`uploads/<task_id>/` 原包、台账、报告、任务元数据或任何 v7 配置资产；清理前后核对原包 SHA-256、size、`mtime_ns`。

## 1. 完成定义

实现只有在以下证据全部存在时才完成：

1. 规划门禁通过，规划产物已提交到 `main`，实现只发生在唯一 worktree。
2. 全部实现质量门禁通过，包括 `verify-one --rule kpi.measurement_units`。
3. 合成包完整覆盖 SC-012，并且确定性重复生成字节级一致。
4. 任务从启动到 snapshot 发布 `≤ 30s`，结果首屏可见 `≤ 2s`，单条证据可见 `≤ 3s`。
5. 首屏不读 manifest/config/evidence/CSV/原始点；范围外 CSV 的 `open/stat/hash` 均为 `0`；每个被选中的 CSV 完整解析次数 `≤ 1`。
6. 清理只删除 `output/<task_id>/kpi/`；`output/<task_id>/` 父目录、`uploads/<task_id>/` 原包、台账、报告、任务元数据和 v7 配置资产均保留，原包 SHA-256、size、`mtime_ns` 不变。
7. 真实包 A/B 两次独立运行均完成，运行前后 SHA-256、size、`mtime_ns` 完全一致，且真实数据未进入 Git。
8. 8 个页面入口 + 9 张 PNG 完成桌面视觉复核；`00-contact-sheet.png` 只是总览，不对应第 9 个入口，其余 8 张 PNG 与 8 个入口一一对应；交互或信息层级变化必须回到效果图评审。

## 2. 规划产物门禁（必须在 main）

```bash
set -euo pipefail
cd /Users/yigui/code/PatrolX

test "$(git branch --show-current)" = main
git status --short
git worktree list

required=(
  specs/044-kpi-base-management/spec.md
  specs/044-kpi-base-management/research.md
  specs/044-kpi-base-management/plan.md
  specs/044-kpi-base-management/data-model.md
  specs/044-kpi-base-management/contracts/kpi-v7-api.md
  specs/044-kpi-base-management/contracts/task-result-files.md
  specs/044-kpi-base-management/quickstart.md
  specs/044-kpi-base-management/tasks.md
  specs/044-kpi-base-management/tdd-ledger.md
  specs/044-kpi-base-management/sc-coverage-matrix.md
  specs/044-kpi-base-management/fixture-provenance.json
  specs/044-kpi-base-management/legacy-cleanup-allowlist.json
  specs/044-kpi-base-management/checklists/requirements.md
)
for file in "${required[@]}"; do
  test -s "$file"
done

assets=(
  specs/044-kpi-base-management/assets/00-contact-sheet.png
  specs/044-kpi-base-management/assets/01-kpi-overview.png
  specs/044-kpi-base-management/assets/02-kpi-evidence.png
  specs/044-kpi-base-management/assets/03-measurement-units.png
  specs/044-kpi-base-management/assets/04-metrics-labels.png
  specs/044-kpi-base-management/assets/05-metric-label-edit.png
  specs/044-kpi-base-management/assets/06-baseline-manage.png
  specs/044-kpi-base-management/assets/07-baseline-edit.png
  specs/044-kpi-base-management/assets/08-tag-dictionary.png
)
for asset in "${assets[@]}"; do
  test -s "$asset"
done

if rg -n '\[NEEDS CLARIFICATION\]' specs/044-kpi-base-management; then
  echo "规格仍有未澄清标记" >&2
  exit 1
fi
```

进入实现前还必须由主控确认并留下可审计记录：

1. `research.md`、`data-model.md`、两份 contracts、本 quickstart 和 `tasks.md` 均已就绪，且与冻结决策一致。
2. `speckit-analyze` 已通过。
3. 两份只读 review 已通过。
4. `tasks.md` 已冻结 v7 API 路径、DTO、错误码、结果文件 schema、T053 精确表 allowlist、`rule_version`、v7 fixture 入口和代表性包名。
5. 8 个页面入口 + 9 张 PNG 已最终确认；`00-contact-sheet.png` 只是总览；`/dicts` 仍只是普通数据字典，KPI 标签字典使用 `/tag-dictionary`。
6. `spec.md`、`plan.md`、`data-model.md`、contracts 和 `tasks.md` 的依赖顺序、文件所有权与 API 前缀无冲突。

任一条件不满足时停止，不创建实现 worktree。

## 3. 提交规划产物并创建唯一 worktree

仅在规划门禁通过后执行。以下命令使用显式 `git add`，禁止 `git add -A`。

```bash
set -euo pipefail
cd /Users/yigui/code/PatrolX

test "$(git branch --show-current)" = main

git add \
  specs/044-kpi-base-management/spec.md \
  specs/044-kpi-base-management/research.md \
  specs/044-kpi-base-management/plan.md \
  specs/044-kpi-base-management/data-model.md \
  specs/044-kpi-base-management/contracts/kpi-v7-api.md \
  specs/044-kpi-base-management/contracts/task-result-files.md \
  specs/044-kpi-base-management/quickstart.md \
  specs/044-kpi-base-management/tasks.md \
  specs/044-kpi-base-management/tdd-ledger.md \
  specs/044-kpi-base-management/sc-coverage-matrix.md \
  specs/044-kpi-base-management/fixture-provenance.json \
  specs/044-kpi-base-management/legacy-cleanup-allowlist.json \
  specs/044-kpi-base-management/checklists/requirements.md \
  specs/044-kpi-base-management/assets/00-contact-sheet.png \
  specs/044-kpi-base-management/assets/01-kpi-overview.png \
  specs/044-kpi-base-management/assets/02-kpi-evidence.png \
  specs/044-kpi-base-management/assets/03-measurement-units.png \
  specs/044-kpi-base-management/assets/04-metrics-labels.png \
  specs/044-kpi-base-management/assets/05-metric-label-edit.png \
  specs/044-kpi-base-management/assets/06-baseline-manage.png \
  specs/044-kpi-base-management/assets/07-baseline-edit.png \
  specs/044-kpi-base-management/assets/08-tag-dictionary.png

test -n "$(git diff --cached --name-only)"
git diff --cached --name-status
git commit -m "docs(kpi): 冻结 044 规划与验收"
git status --short

for file in \
  specs/044-kpi-base-management/spec.md \
  specs/044-kpi-base-management/research.md \
  specs/044-kpi-base-management/plan.md \
  specs/044-kpi-base-management/data-model.md \
  specs/044-kpi-base-management/contracts/kpi-v7-api.md \
  specs/044-kpi-base-management/contracts/task-result-files.md \
  specs/044-kpi-base-management/quickstart.md \
  specs/044-kpi-base-management/tasks.md
do
  git cat-file -e "HEAD:$file"
done
```

确认规划提交已在 `main` 后，创建或复用该功能唯一 worktree：

```bash
set -euo pipefail
REPO=/Users/yigui/code/PatrolX
WORKTREE="$REPO/.worktrees/feature-044-kpi-base-management"
BRANCH=feature/044-kpi-base-management

cd "$REPO"
test "$(git branch --show-current)" = main
git worktree list

branch_worktrees() {
  git worktree list --porcelain |
    awk -v ref="refs/heads/$BRANCH" '$1 == "branch" && $2 == ref { count += 1 } END { print count + 0 }'
}

existing="$(branch_worktrees)"
if [ "$existing" -gt 0 ]; then
  test "$existing" -eq 1
  test -d "$WORKTREE"
elif git show-ref --verify --quiet "refs/heads/$BRANCH"; then
  test ! -e "$WORKTREE"
  git worktree add "$WORKTREE" "$BRANCH"
else
  test ! -e "$WORKTREE"
  git worktree add "$WORKTREE" -b "$BRANCH" main
fi

test "$(branch_worktrees)" -eq 1
test "$(git -C "$WORKTREE" branch --show-current)" = "$BRANCH"
git -C "$WORKTREE" merge-base --is-ancestor main HEAD
git worktree list
git -C "$WORKTREE" status --short
```

若该分支已由其他路径检出但路径不是上述唯一 worktree，停止并报告，不得删除、移动或重建其他任务现场。

## 4. 实现质量门禁

全部命令在实现 worktree 执行。运行数据放在仓库外；`e2e-install` 仅需在机器首次安装 Chromium。

```bash
set -euo pipefail
REPO=/Users/yigui/code/PatrolX
WORKTREE="$REPO/.worktrees/feature-044-kpi-base-management"
BRANCH=feature/044-kpi-base-management
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"
EVIDENCE_ROOT="${PATROLX_EVIDENCE_ROOT:-/tmp/patrolx-044-evidence-$(id -u)}"
QUALITY_ROOT="$EVIDENCE_ROOT/quality"
E2E_ROOT="$EVIDENCE_ROOT/e2e"

cd "$WORKTREE"
test "$(git branch --show-current)" = "$BRANCH"
git worktree list
test -x "$PYTHON"
"$PYTHON" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'

rm -rf "$QUALITY_ROOT" "$E2E_ROOT"
mkdir -p \
  "$QUALITY_ROOT/uploads" \
  "$QUALITY_ROOT/output" \
  "$QUALITY_ROOT/local_run" \
  "$QUALITY_ROOT/data"

export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"
export PATROLX_BASE_DIR="$WORKTREE"
export PATROLX_UPLOADS_DIR="$QUALITY_ROOT/uploads"
export PATROLX_OUTPUT_DIR="$QUALITY_ROOT/output"
export PATROLX_LOCAL_RUN_DIR="$QUALITY_ROOT/local_run"
export PATROLX_SQLITE_PATH="$QUALITY_ROOT/data/patrolx.db"
export PATROLX_CONFIG_DIR="$WORKTREE/deploy/config"
export PATROLX_E2E_DIR="$E2E_ROOT"

"$PYTHON" build.py lock --check
"$PYTHON" build.py run-lock --check
"$PYTHON" build.py install
"$PYTHON" build.py web-install
"$PYTHON" build.py lint
# 普通 Python 测试唯一入口；内部显式排除 tests/performance
"$PYTHON" build.py test
"$PYTHON" tests/fixtures/make_real_package.py "$PATROLX_UPLOADS_DIR"
"$PYTHON" build.py contract
"$PYTHON" build.py gen-web-api
git diff --exit-code -- web/src/api/client.ts
"$PYTHON" build.py verify-one --rule kpi.measurement_units
"$PYTHON" build.py verify
"$PYTHON" build.py web-build
( cd web && npm test )
"$PYTHON" build.py e2e-install
"$PYTHON" build.py e2e
```

门禁说明：

- `lock --check` 只检查依赖安装锁，`run-lock --check` 只检查 T003A 运行锁；两者不得混用。
- `lint`、`test`、`contract`、`gen-web-api`、`verify`、`web-build`、`e2e`、`npm test`、`verify-one --rule kpi.measurement_units` 缺一不可。
- 普通 E2E、性能、`verify`、`verify-one` 与真实包 A/B 共用 T003A 同一运行锁；`npm e2e` 与 `"$PYTHON" build.py e2e` 都是受锁保护的显式入口，不得绕过运行锁直接调用 Playwright。
- 数据库、端口清单、uploads、output、trace、截图和 test-results 全部位于仓库外 `$PATROLX_EVIDENCE_ROOT`；禁止写入 worktree。
- `gen-web-api` 后若 `web/src/api/client.ts` 有差异，先检查并提交生成结果，再在干净代码树上重跑该门禁。
- `e2e` 只覆盖功能路径：完整 v7 用户路径、旧 KPI 请求数为 `0` 和 retention 清理；首屏/证据性能、范围外读取计数和 P95 门禁必须在第 7 节的独立性能命令中执行，不得混入 `build.py e2e`。
- `verify-one` 只用于证明 `kpi.measurement_units` 可独立重跑；不得替代 `verify` 和 `e2e`。
- 普通 Python 测试唯一入口固定为 `"$PYTHON" build.py test`；该入口内部显式排除 `tests/performance`，不得直接运行裸 pytest，也不得依赖测试自行 skip。

## 5. 合成包与 SC-012

实现阶段必须扩展 `tests/fixtures/make_real_package.py`，输出至少一个 `KPI_V7_` 前缀的代表性包，并保持固定时间戳、固定 ID 和重复生成字节级幂等。

```bash
set -euo pipefail
WORKTREE=/Users/yigui/code/PatrolX/.worktrees/feature-044-kpi-base-management
EVIDENCE_ROOT="${PATROLX_EVIDENCE_ROOT:-/tmp/patrolx-044-evidence-$(id -u)}"
SYNTH_ROOT="$EVIDENCE_ROOT/synth"
SYNTH_A="$SYNTH_ROOT/a"
SYNTH_B="$SYNTH_ROOT/b"
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"

cd "$WORKTREE"
test -x "$PYTHON"
"$PYTHON" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'
rm -rf "$SYNTH_ROOT"
mkdir -p "$SYNTH_A" "$SYNTH_B"

"$PYTHON" tests/fixtures/make_real_package.py "$SYNTH_A"
"$PYTHON" tests/fixtures/make_real_package.py "$SYNTH_B"

"$PYTHON" - "$SYNTH_A" "$SYNTH_B" <<'PY'
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

left, right = (Path(value) for value in sys.argv[1:3])

def fingerprint(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result

if fingerprint(left) != fingerprint(right):
    raise SystemExit("合成样例包重复生成不幂等")
print("合成样例重复生成字节级一致")
PY

SYNTH_PACKAGE="$(find "$SYNTH_A" -maxdepth 1 -type f -name 'KPI_V7_*.zip' -print -quit)"
test -n "$SYNTH_PACKAGE"
printf 'SYNTH_PACKAGE=%s\n' "$SYNTH_PACKAGE"
```

代表性包必须同时覆盖 SC-012：

- CPU 当天最大值超过冻结基线。
- 成功率当天最低值低于 `100%`。
- 失败数当天合计大于 `0`。
- 内存上升趋势。
- 无基线。
- 无有效点。
- 未知指标。
- 缺失文件。
- 多个周期。
- 同时包含正常路径和关键边界，不能只覆盖某种状态。

还必须包含排除/反例边界：

- Node Metric Unit、Container Process Metric Unit、Container Ports。
- 分卷 `1/2` 排除，分卷 `0` 纳入。
- `1440m` 排除；`15m → 30m → 60m → 5m` 优先级。
- `Reliability != Reliable`、非空 `Cause`、非法时间、3 天窗口内外。
- 损坏 evidence、无匹配文件和仅展示指标。

对应自动化测试必须显式断言以上场景在 API、结果文件或界面中真实可见；只生成数据而不验证结果不算覆盖。

## 6. 启动与 v7 API 冒烟

使用仓库外临时根启动服务，禁止把运行数据写入 worktree。终端 A：

```bash
set -euo pipefail
WORKTREE=/Users/yigui/code/PatrolX/.worktrees/feature-044-kpi-base-management
EVIDENCE_ROOT="${PATROLX_EVIDENCE_ROOT:-/tmp/patrolx-044-evidence-$(id -u)}"
QA_ROOT="$EVIDENCE_ROOT/qa"
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"

rm -rf "$QA_ROOT"
mkdir -p "$QA_ROOT/uploads" "$QA_ROOT/output" "$QA_ROOT/local_run" "$QA_ROOT/data"

export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"
export PATROLX_BASE_DIR="$WORKTREE"
export PATROLX_UPLOADS_DIR="$QA_ROOT/uploads"
export PATROLX_OUTPUT_DIR="$QA_ROOT/output"
export PATROLX_LOCAL_RUN_DIR="$QA_ROOT/local_run"
export PATROLX_SQLITE_PATH="$QA_ROOT/data/patrolx.db"
export PATROLX_CONFIG_DIR="$WORKTREE/deploy/config"
export API_PORT=18000
export WEB_PORT=15173
export VITE_API_PROXY="http://127.0.0.1:$API_PORT"

cd "$WORKTREE"
test -x "$PYTHON"
test -x "$WORKTREE/.venv/bin/python"
"$WORKTREE/.venv/bin/python" -m app.cli create-default-admin \
  --username qa-admin \
  --password 'qa-admin-123'

"$PYTHON" build.py run -- \
  --host 127.0.0.1 \
  --port "$API_PORT" \
  --web-host 127.0.0.1 \
  --web-port "$WEB_PORT" \
  --no-reload \
  --dev-web
```

终端 B 执行健康检查、任务创建、计时和 v7 KPI 冒烟：

```bash
set -euo pipefail
WORKTREE=/Users/yigui/code/PatrolX/.worktrees/feature-044-kpi-base-management
EVIDENCE_ROOT="${PATROLX_EVIDENCE_ROOT:-/tmp/patrolx-044-evidence-$(id -u)}"
QA_ROOT="$EVIDENCE_ROOT/qa"
SYNTH_ROOT="$EVIDENCE_ROOT/synth"
API_BASE="http://127.0.0.1:18000"
WEB_BASE="http://127.0.0.1:15173"
KPI_BASE="$API_BASE/api/v7/kpi"
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"
SYNTH_PACKAGE="$(find "$SYNTH_ROOT/a" -maxdepth 1 -type f -name 'KPI_V7_*.zip' -print -quit)"

test -x "$PYTHON"

wait_for_url() {
  url="$1"
  attempts=30
  until curl -fsS "$url" >/dev/null; do
    attempts=$((attempts - 1))
    test "$attempts" -gt 0 || {
      echo "服务未就绪: $url" >&2
      exit 1
    }
    sleep 1
  done
}

test -f "$SYNTH_PACKAGE"
wait_for_url "$API_BASE/healthz"
wait_for_url "$WEB_BASE/"

LOGIN_JSON="$(curl -fsS -H 'Content-Type: application/json' \
  -d '{"username":"qa-admin","password":"qa-admin-123"}' \
  "$API_BASE/api/v1/auth/login")"
TOKEN="$(printf '%s' "$LOGIN_JSON" | "$PYTHON" -c 'import json,sys; print(json.load(sys.stdin)["token"])')"

START_MS="$("$PYTHON" -c 'import time; print(time.time_ns() // 1_000_000)')"
curl -fsS -H "Authorization: Bearer $TOKEN" \
  -o "$QA_ROOT/synth-upload.json" \
  -F "package_file=@$SYNTH_PACKAGE" \
  -F 'package_kind=inspection' \
  -F 'province=北京' \
  -F 'operator=移动' \
  -F 'product=UMF' \
  "$API_BASE/api/v3/tasks"

TASK_ID="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["task_id"])' "$QA_ROOT/synth-upload.json")"
KPI_RESULT_DIR="$QA_ROOT/output/$TASK_ID/kpi"

while true; do
  SNAPSHOT_MS="$("$PYTHON" -c 'import time; print(time.time_ns() // 1_000_000)')"
  if [ -f "$KPI_RESULT_DIR/current.json" ]; then
    SNAPSHOT_ELAPSED_MS="$((SNAPSHOT_MS - START_MS))"
    test "$SNAPSHOT_ELAPSED_MS" -le 30000
    break
  fi

  # 仅轮询普通任务状态元数据；此接口不是 KPI 结果读取。
  TASK_JSON="$(curl -fsS -H "Authorization: Bearer $TOKEN" "$API_BASE/api/v2/tasks/$TASK_ID")"
  STATUS="$(printf '%s' "$TASK_JSON" | "$PYTHON" -c 'import json,sys; print(json.load(sys.stdin)["status"])')"
  test "$STATUS" != failed || {
    echo "任务失败: $TASK_ID" >&2
    exit 1
  }
  ELAPSED_MS="$("$PYTHON" -c 'import time; print(time.time_ns() // 1_000_000)')"
  test "$((ELAPSED_MS - START_MS))" -le 30000
  sleep 0.25
done

while true; do
  # 仅轮询普通任务状态元数据；此接口不是 KPI 结果读取。
  TASK_JSON="$(curl -fsS -H "Authorization: Bearer $TOKEN" "$API_BASE/api/v2/tasks/$TASK_ID")"
  STATUS="$(printf '%s' "$TASK_JSON" | "$PYTHON" -c 'import json,sys; print(json.load(sys.stdin)["status"])')"
  if [ "$STATUS" = completed ]; then
    break
  fi
  test "$STATUS" != failed || {
    echo "任务失败: $TASK_ID" >&2
    exit 1
  }
  TOTAL_MS="$("$PYTHON" -c 'import time; print(time.time_ns() // 1_000_000)')"
  test "$((TOTAL_MS - START_MS))" -le 30000
  sleep 0.25
done

curl -fsS -H "Authorization: Bearer $TOKEN" \
  "$KPI_BASE/tasks/$TASK_ID/summary" \
  -o "$QA_ROOT/summary.json"
curl -fsS -H "Authorization: Bearer $TOKEN" \
  "$KPI_BASE/tasks/$TASK_ID/metrics?page=1&page_size=10" \
  -o "$QA_ROOT/metrics.json"
"$PYTHON" -m json.tool "$QA_ROOT/summary.json" >/dev/null
"$PYTHON" -m json.tool "$QA_ROOT/metrics.json" >/dev/null

printf 'TASK_ID=%s\nSNAPSHOT_ELAPSED_MS=%s\n' "$TASK_ID" "$SNAPSHOT_ELAPSED_MS"
```

浏览器打开 `http://127.0.0.1:15173`，使用 `qa-admin / qa-admin-123` 登录，至少完成：

- “基础指标”父菜单只显示四个配置入口；旧 KPI 菜单不出现。
- `/dicts` 与 `/tag-dictionary` 是不同入口且内容不混淆。
- 任务详情是 KPI 结果唯一入口；三视图、筛选、空状态和 409 重建提示可正确显示。
- 证据抽屉打开前不加载原始点；打开后显示 3 天摘要、对象、来源文件和行号、分卷、周期与冻结基线。
- 对照 `assets/00-contact-sheet.png` 至 `assets/08-tag-dictionary.png` 完成 1280、1440、1920 三种桌面宽度视觉复核。

## 7. 性能硬门禁

性能以可重复生成的 v7 代表性合成包和固定桌面参考环境为准。以下值必须由自动化测试测量并直接导致失败，不能只写日志或人工估算：

- 任务：`POST` 开始到 `output/<task_id>/kpi/current.json` 发布完成 `≤ 30000ms`。
- 首屏：结果页请求开始到关键内容可见 `≤ 2000ms`。
- 证据：点击“查看”开始到该证据内容可见 `≤ 3000ms`。
- 首屏读取：CSV 读取数 `= 0`、原始点读取数 `= 0`、evidence 读取数 `= 0`（对应的 evidence HTTP 请求数也为 `0`）。
- 范围外 CSV：`open = 0`、`stat = 0`、`hash = 0`。
- 单 CSV：每个被选中 CSV 的完整解析次数 `≤ 1`。
- 请求边界：新页面的所有 KPI 网络请求均以 `/api/v7/kpi/` 开始；旧 KPI 请求数 `= 0`。
- 证据按需：单条下钻只读取该指标最近 3 天所需 evidence，不预读其他指标或全部 evidence。

性能 E2E 必须保留 trace、请求列表和耗时/计数断言结果。后端和前端性能唯一入口分别为 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend` 与 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web`；阈值失败、计数缺失或无法观测均视为门禁失败，必须 fail-closed，不得 skip。普通 Python 测试唯一入口为 `"$PYTHON" build.py test`，性能测试不得并入普通测试或 `"$PYTHON" build.py e2e`。

```bash
set -euo pipefail
WORKTREE=/Users/yigui/code/PatrolX/.worktrees/feature-044-kpi-base-management
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"
cd "$WORKTREE"
test -x "$PYTHON"

# 后端性能：唯一 build.py 入口，获取 T003A 运行锁
PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend

# 前端性能：唯一 build.py 入口，获取 T003A 运行锁
PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web
```

## 8. 清理与资产保留

retention 场景必须创建真实 KPI snapshot 后触发清理，并在同一次测试中保存清理前后的证据。清理只允许删除 `output/<task_id>/kpi/`，不得删除整个 `output/<task_id>/`、`uploads/<task_id>/`、台账、报告、任务元数据或 v7 配置资产。失败条件如下：

- `output/<task_id>/kpi/` 仍存在。
- `output/<task_id>/` 父目录被删除。
- `uploads/<task_id>/` 不存在，或其中原包的 SHA-256、size、`mtime_ns` 任一项发生变化。
- v7 配置资产任一表的业务键集合、计数或摘要发生变化：`kpi_v7_measurement_units`、`kpi_v7_measurement_objects`、`kpi_v7_metric_definitions`、`kpi_v7_metric_bindings`、`kpi_v7_tag_definitions`、`kpi_v7_metric_tags`、`kpi_v7_baselines`、`kpi_v7_baseline_revisions`、`kpi_v7_config_audits`。
- 台账、设备、观测、变更审计、规则归属、任务最小元数据或认证资产被 KPI 清理误删。
- 数据库仍存在指向已清理 KPI 结果的孤儿引用。

测试证据必须明确输出“KPI 快照目录已删除、任务输出父目录保留、上传原包存在、原包 SHA-256/size/mtime_ns 不变、v7 配置资产摘要不变”。以下 shell 用于人工复验；`TASK_ID`、`UPLOAD_SHA256_BEFORE`、`UPLOAD_SIZE_BEFORE` 和 `UPLOAD_MTIME_NS_BEFORE` 必须取 retention 测试清理前记录的值。

```bash
set -euo pipefail
EVIDENCE_ROOT="${PATROLX_EVIDENCE_ROOT:-/tmp/patrolx-044-evidence-$(id -u)}"
QA_ROOT="${QA_ROOT:-$EVIDENCE_ROOT/qa}"
TASK_ID="${TASK_ID:?请提供 retention 测试任务 ID}"
UPLOAD_SHA256_BEFORE="${UPLOAD_SHA256_BEFORE:?请提供清理前原包 SHA-256}"
UPLOAD_SIZE_BEFORE="${UPLOAD_SIZE_BEFORE:?请提供清理前原包 size}"
UPLOAD_MTIME_NS_BEFORE="${UPLOAD_MTIME_NS_BEFORE:?请提供清理前原包 mtime_ns}"
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"

test -x "$PYTHON"
test ! -e "$QA_ROOT/output/$TASK_ID/kpi"
test -d "$QA_ROOT/output/$TASK_ID"
test -d "$QA_ROOT/uploads/$TASK_ID"
UPLOAD_PACKAGE="$(find "$QA_ROOT/uploads/$TASK_ID" -type f \( -name '*.zip' -o -name '*.tar.gz' \) -print -quit)"
test -n "$UPLOAD_PACKAGE"
"$PYTHON" - "$UPLOAD_PACKAGE" "$UPLOAD_SHA256_BEFORE" "$UPLOAD_SIZE_BEFORE" "$UPLOAD_MTIME_NS_BEFORE" <<'PY'
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

path = Path(sys.argv[1])
stat = path.stat()
actual = {
    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    "size": stat.st_size,
    "mtime_ns": stat.st_mtime_ns,
}
expected = {
    "sha256": sys.argv[2],
    "size": int(sys.argv[3]),
    "mtime_ns": int(sys.argv[4]),
}
if actual != expected:
    raise SystemExit(f"上传原包指纹变化: before={expected!r} after={actual!r}")
print(f"KPI 快照已删除，任务输出父目录保留，上传原包仍在，指纹={actual!r}")
PY
```

## 9. 真实包隔离 A/B 验收

真实包路径由维护者提供，必须位于仓库和 worktree 之外。不得复制、移动、重命名、删除或覆盖原包；不得提交原包、解压内容、日志、报告、截图、数据库或临时输出。

```bash
set -euo pipefail
REPO=/Users/yigui/code/PatrolX
WORKTREE="$REPO/.worktrees/feature-044-kpi-base-management"
REAL_PACKAGE="${REAL_PACKAGE:?请设置真实包绝对路径}"
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"
EVIDENCE_ROOT="${PATROLX_EVIDENCE_ROOT:-/tmp/patrolx-044-evidence-$(id -u)}"
export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"

test -f "$REAL_PACKAGE"
test -x "$PYTHON"
REAL_PACKAGE="$("$PYTHON" -c 'import pathlib,sys; print(pathlib.Path(sys.argv[1]).resolve())' "$REAL_PACKAGE")"
case "$REAL_PACKAGE" in
  "$REPO"/*|"$WORKTREE"/*)
    echo "真实包不得位于仓库或 worktree 内" >&2
    exit 1
    ;;
esac

fingerprint_package() {
  "$PYTHON" - "$1" <<'PY'
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
stat = path.stat()
print(json.dumps({
    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    "size": stat.st_size,
    "mtime_ns": stat.st_mtime_ns,
}, ensure_ascii=False, sort_keys=True))
PY
}

for run in a b; do
  RUN_ROOT="$EVIDENCE_ROOT/real-package/run-${run}"
  rm -rf "$RUN_ROOT"
  mkdir -p "$RUN_ROOT/uploads" "$RUN_ROOT/output" "$RUN_ROOT/local_run" "$RUN_ROOT/data"
  fingerprint_package "$REAL_PACKAGE" > "$RUN_ROOT/package.before.json"
done
```

开始运行前必须冻结并记录以下验收元数据；任一项缺失时 T055 必须阻塞，禁止用合成包替代：

- 真实包绝对路径仅用于运行现场，不写入 Git。
- SHA-256、size、mtime_ns，并与维护者提供的冻结值逐项相等。
- 省份、运营商、产品形态、版本，以及两轮使用的相同任务元数据。
- 预期 KPI、预期失败项和预期空状态；A/B 归一化比较必须按这些冻结预期判断，不得运行后临时补写。

冻结值必须落到仓库外 `$PATROLX_EVIDENCE_ROOT/real-package/frozen-expectations.json`，其中路径字段只保存在证据根；Git 中不得出现真实包路径或业务内容。

依次启动 A、B 两套独立服务；不得同时复用任何 input、output 或数据库目录：

1. A 使用 `$PATROLX_EVIDENCE_ROOT/real-package/run-a`，B 使用 `$PATROLX_EVIDENCE_ROOT/real-package/run-b`。
2. 每轮分别把输入 `PATROLX_UPLOADS_DIR`、输出 `PATROLX_OUTPUT_DIR`、运行目录 `PATROLX_LOCAL_RUN_DIR` 和数据库 `PATROLX_SQLITE_PATH` 指向对应运行根；不同轮次不得共享任何目录或数据库。
3. 两轮使用同一真实包和相同任务元数据；每轮都必须是新任务执行，不得把同一现场恢复当作第二次运行。
4. 两轮分别等待 KPI snapshot 发布和任务完成，并从任务详情进入结果页和证据抽屉。
5. 两次运行的结构和关键判定必须一致；差异只允许时间戳、generation ID、随机 ID 和绝对路径等已冻结可忽略字段。归一化比较必须由自动化验收测试完成。
6. 任一运行都不得读取旧 KPI 表，不得回退旧接口，也不得依赖共享运行现场。

每次运行结束并停止服务后执行：

```bash
set -euo pipefail
REAL_PACKAGE="${REAL_PACKAGE:?请设置真实包绝对路径}"
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"
EVIDENCE_ROOT="${PATROLX_EVIDENCE_ROOT:-/tmp/patrolx-044-evidence-$(id -u)}"
export PATROLX_EVIDENCE_ROOT="$EVIDENCE_ROOT"

fingerprint_package() {
  "$PYTHON" - "$1" <<'PY'
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
stat = path.stat()
print(json.dumps({
    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    "size": stat.st_size,
    "mtime_ns": stat.st_mtime_ns,
}, ensure_ascii=False, sort_keys=True))
PY
}

test -x "$PYTHON"
for run in a b; do
  RUN_ROOT="$EVIDENCE_ROOT/real-package/run-${run}"
  test -d "$RUN_ROOT/output"
  test -f "$RUN_ROOT/data/patrolx.db"
  fingerprint_package "$REAL_PACKAGE" > "$RUN_ROOT/package.after.json"
  cmp "$RUN_ROOT/package.before.json" "$RUN_ROOT/package.after.json"
  printf '真实包运行 %s 前后 SHA-256、size、mtime_ns 一致\n' "$run"
done
```

真实包验收仍不能由单个脚本替代的步骤：由维护者选择真实包、启动每轮独立服务、操作浏览器路径，并判断业务空状态/异常是否合理。结构归一出差异和关键判定应由 `tasks.md` 冻结的验收测试自动完成。

## 10. 旧 API 退役与 T053 旧结构删除

### 旧 API 实际退役基线

以 T049A/T049B 前的当前 OpenAPI 为基线，旧 KPI API 必须按操作级 manifest 验收，不得只比较路径数量：

| 版本 | paths | operations |
| --- | ---: | ---: |
| v2 | 5 | 5 |
| v5 | 14 | 17 |
| v6 | 18 | 20 |
| 合计 | 37 | 42 |

迁移 4 个 v6 rule-network-assignment paths / 4 operations：

- `GET /api/v6/kpi/rule-network-assignments`
- `POST /api/v6/kpi/rule-network-assignments/batch`
- `GET /api/v6/kpi/rule-network-assignments/audits`
- `PATCH /api/v6/kpi/rule-network-assignments/{rule_code}`

退役 33 paths / 38 operations（37-4 = 33，42-4 = 38）。操作级 manifest 必须逐项记录版本、method、path、处置（`migrate` 或 `retire`）、v7 replacement（迁移项必填）和校验结果，并证明合计与上述计数勾稽；不得只记录路径或凭文件名推断操作。

T053 只能在 T001-T052 新链路、发布、清理、旧 API 退役和“不依赖旧表”测试全部通过后执行，且必须单写、最后执行。T049A/T049B/T049C 已完成旧 API 与客户端退役，T053 只删除旧数据与服务结构，不承担 API 行为切换。旧 v2/v5/v6 KPI 表/API 不迁移、不回填、不双读、不双写，也不作为 v7 读取回退；不保留旧配置迁移流程、兼容层、代理或隐式重算。

T053 使用固定的 **25-name cleanup manifest**。其中 23 个是当前可能存在的旧表名，另 2 个是历史 no-op tombstone；清单长度不代表现存表数量，只允许精确名称 allowlist，禁止 `kpi_*`、`%kpi%`、表名前缀、正则、动态发现或按现有表集合推导删除集合。

23 个当前可能存在的旧表名：

```text
kpi_measurement_resources
kpi_measurement_bindings
kpi_measurement_derived
kpi_metric_maintenance_configs
kpi_metric_maintenance_audits
kpi_v6_measurement_resources
kpi_v6_measurement_units
kpi_v6_measurement_bindings
kpi_v6_measurement_derived
kpi_v6_metric_maintenance_configs
kpi_team_focus_revisions
kpi_team_focus_items
kpi_legacy_recovery_audits
kpi_pending_attributions
kpi_maintenance_operations
task_kpi_scope_snapshots
task_kpi_scope_items
task_kpi_metric_results_v6
task_kpi_metric_daily_aggregates_v6
task_kpi_point_generations
task_kpi_point_files
task_kpi_point_generation_locks
task_kpi_point_read_leases
```

2 个历史 no-op tombstone：

```text
task_kpi_points
task_kpi_points_v6
```

删除验收必须证明：

- 25-name cleanup manifest 已按精确名称执行；23 个可能存在的旧表已不存在，2 个 tombstone 缺失时安全 no-op，且没有任何表被宽泛匹配误删。
- 新代码不 import 旧 KPI models/services，`app/services/task_db.py` 与 `app/models/db.py` 不再包含旧迁移、repair 或 fixture 初始化调用，初始化不再创建旧表或旧数据。
- 旧 KPI 前端/API 请求数为 `0`，KPI 请求全部命中 `/api/v7/kpi/...`。
- `kpi_rule_assignment_states`、`kpi_rule_network_assignments`、`kpi_rule_assignment_global_state`、`kpi_rule_assignment_audits`、`task_data_purge_jobs`、`schema_migrations`、台账、任务、普通规则结果和认证资产保留。
- v7 配置资产保持完整，任务清理不会删除 `uploads/<task_id>/` 原包或任何 v7 配置资产。
- 保留资产的业务键集合、计数和摘要与 T053 前一致。
- `schema_migrations` 不进入物理删除 allowlist；既有记录不得修改或删除，只允许在 DDL 同一事务内新增 `044_drop_legacy_kpi_tables_v7`，重复执行必须幂等。
- T053 必须删除旧 ORM 类，并验证二次 `init_db()`、二次 `Base.metadata.create_all()` 均不会重新创建 allowlist 中的旧表。

## 11. 最终 Git 审计

在实现 worktree 提交前执行：

```bash
set -euo pipefail
cd /Users/yigui/code/PatrolX/.worktrees/feature-044-kpi-base-management
PYTHON="${PYTHON:-/Users/yigui/.local/bin/python3.12}"

git status --short
git diff --cached --name-status
git diff --cached --name-only

test -x "$PYTHON"
"$PYTHON" - <<'PY'
from __future__ import annotations

import subprocess
from pathlib import PurePosixPath

files = subprocess.check_output(
    ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
    text=True,
).splitlines()

forbidden_roots = {"uploads", "output", "data", "local_run"}
forbidden_suffixes = (
    ".zip",
    ".tar.gz",
    ".tgz",
    ".db",
    ".sqlite",
    ".log",
    ".png",
)
bad_roots = [
    path
    for path in files
    if PurePosixPath(path).parts
    and PurePosixPath(path).parts[0] in forbidden_roots
    and not path.endswith(".gitkeep")
]
bad_files = [
    path
    for path in files
    if path.endswith(forbidden_suffixes)
    and not path.startswith("specs/044-kpi-base-management/assets/")
]
if bad_roots or bad_files:
    raise SystemExit(f"暂存区包含运行数据、归档或未确认派生文件: {bad_roots + bad_files}")
print("暂存区未包含运行数据、归档或未确认派生文件")
PY
```

最终人工确认 `git diff --cached --name-status` 中每个文件都属于本次实现会话。若真实数据已进入索引或提交，立即停止提交和推送并报告；不得用删除当前文件掩盖历史。

## 12. 最终检查清单

- [ ] 规划产物齐全，`speckit-analyze` 和两份只读 review 通过。
- [ ] 规划产物已显式暂存并提交到 `main`，实现只在唯一 worktree 中进行。
- [ ] `lock --check`（依赖安装锁）与 `run-lock --check`（T003A 运行锁）分别通过；`lint`、`test`、`contract`、`gen-web-api`、`verify`、`web-build`、`e2e`、`npm test`、`verify-one --rule kpi.measurement_units` 全部通过。
- [ ] 独立后端 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-backend` 和独立前端 `PATROLX_RUN_PERF=1 "$PYTHON" build.py perf-web` 门禁通过，未混入普通 test/e2e；普通 Python 测试唯一入口为 `"$PYTHON" build.py test`。
- [ ] 合成包覆盖 SC-012，重复生成字节级一致。
- [ ] 任务 snapshot `≤ 30s`，首屏 `≤ 2s`，证据 `≤ 3s`。
- [ ] 首屏 CSV、原始点、evidence 读取为 `0`；范围外 CSV `open/stat/hash = 0`；单 CSV 完整解析 `≤ 1`；旧 KPI 请求为 `0`。
- [ ] 清理后 `output/<task_id>/kpi/` 删除，`output/<task_id>/` 父目录、`uploads/<task_id>/` 原包、台账、报告、任务元数据和 v7 配置资产保留；原包 SHA-256、size、`mtime_ns` 不变。
- [ ] 真实包 A/B 两次独立运行结构与关键判定一致。
- [ ] 真实包运行前后 SHA-256、size、`mtime_ns` 一致。
- [ ] T049A/T049B/T049C 已移除旧 KPI 前端入口、routes、OpenAPI 与客户端调用；T053 仅按精确 allowlist 删除旧结构，旧 v2/v5/v6 KPI 表/API 未迁移、未回填、未双读。
- [ ] 长期数据库无任务级 KPI 结果、日聚合、原始点或孤儿引用。
- [ ] 8 个页面入口 + 9 张 PNG 完成桌面视觉复核；`00-contact-sheet.png` 只是总览。
- [ ] Git 最终审计通过，无任何真实数据或运行产物入库。
