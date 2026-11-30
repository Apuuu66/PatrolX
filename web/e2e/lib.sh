#!/usr/bin/env bash
# PatrolX E2E 公共 shell 库：只定义函数，不直接执行。
# 约定：所有证据必须落在仓库外且显式指定的 $PATROLX_EVIDENCE_ROOT 下。

PATROLX_EVIDENCE_ROOT_ENV="PATROLX_EVIDENCE_ROOT"

patrolx_die() {
  echo "patrolx: $*" >&2
  exit 1
}

# 输出 JSON 字符串内容（不含两侧引号）。
patrolx_json_escape() {
  local value="${1:-}"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  value="${value//$'\r'/\\r}"
  value="${value//$'\n'/\\n}"
  value="${value//$'\t'/\\t}"
  printf '%s' "$value"
}

patrolx_is_inside_repo() {
  local target="$1"
  local repo_root="$2"
  if [ "$target" = "$repo_root" ]; then
    return 0
  fi
  case "$target" in
    "$repo_root"/*) return 0 ;;
  esac
  return 1
}

# 词法归一化绝对路径：折叠重复分隔符、. 与 ..，不解析符号链接。
patrolx_normalize_abs() {
  local raw="$1"
  if [ -z "$raw" ]; then
    patrolx_die "缺少 PATROLX_EVIDENCE_ROOT；E2E 证据目录必须显式指定在仓库外"
  fi
  if [[ "$raw" != /* ]]; then
    patrolx_die "PATROLX_EVIDENCE_ROOT 必须是绝对路径：$raw"
  fi
  local rest="${raw#/}"
  local normalized=""
  local part
  while [ -n "$rest" ]; do
    part="${rest%%/*}"
    if [ "$rest" = "$part" ]; then
      rest=""
    else
      rest="${rest#*/}"
    fi
    [ -n "$part" ] || continue
    case "$part" in
      .) ;;
      ..)
        if [ -z "$normalized" ]; then
          patrolx_die "PATROLX_EVIDENCE_ROOT 不能越过根目录：$raw"
        fi
        normalized="${normalized%/*}"
        [ -n "$normalized" ] || normalized="/"
        ;;
      *)
        if [ -z "$normalized" ]; then
          normalized="/$part"
        else
          normalized="$normalized/$part"
        fi
        ;;
    esac
  done
  [ -n "$normalized" ] || normalized="/"
  printf '%s\n' "$normalized"
}

patrolx_has_dot_tmp_segment() {
  local target="${1#/}"
  local segment
  while [ -n "$target" ]; do
    segment="${target%%/*}"
    if [ "$segment" = ".tmp" ]; then
      return 0
    fi
    if [ "$target" = "$segment" ]; then
      target=""
    else
      target="${target#*/}"
    fi
  done
  return 1
}

# 校验并创建仓库外 evidence root，向 stdout 输出 canonical 路径。
# 必须先词法校验再 mkdir，确保仓库内路径不会产生任何目录。
patrolx_require_evidence_root() {
  local repo_root_raw="$1"
  if [ -z "${PATROLX_EVIDENCE_ROOT:-}" ]; then
    patrolx_die "缺少 PATROLX_EVIDENCE_ROOT；E2E 证据目录必须显式指定在仓库外"
  fi
  local normalized
  normalized="$(patrolx_normalize_abs "$PATROLX_EVIDENCE_ROOT")" || return 1
  if patrolx_has_dot_tmp_segment "$normalized"; then
    patrolx_die "PATROLX_EVIDENCE_ROOT 不得包含 .tmp 路径段：$normalized"
  fi
  local repo_root
  repo_root="$(cd "$repo_root_raw" && pwd -P)" || patrolx_die "无法解析仓库根目录：$repo_root_raw"
  if patrolx_is_inside_repo "$normalized" "$repo_root"; then
    patrolx_die "PATROLX_EVIDENCE_ROOT 必须位于仓库外：$normalized"
  fi

  # 在 mkdir 之前解析最近的已存在祖先，拦截指向仓库内的符号链接。
  local probe="$normalized"
  local missing=""
  local resolved_probe
  local resolved
  while [ ! -e "$probe" ]; do
    missing="/$(basename "$probe")$missing"
    probe="$(dirname "$probe")"
    if [ "$probe" = "/" ]; then
      break
    fi
  done
  resolved_probe="$(cd "$probe" && pwd -P)" || patrolx_die "无法解析 PATROLX_EVIDENCE_ROOT 的上级目录：$probe"
  resolved="$resolved_probe$missing"
  if patrolx_is_inside_repo "$resolved" "$repo_root"; then
    patrolx_die "PATROLX_EVIDENCE_ROOT 必须位于仓库外：$resolved"
  fi

  mkdir -p "$normalized" || patrolx_die "无法创建 PATROLX_EVIDENCE_ROOT：$normalized"
  local canonical
  canonical="$(cd "$normalized" && pwd -P)" || patrolx_die "无法解析 PATROLX_EVIDENCE_ROOT：$normalized"
  if patrolx_is_inside_repo "$canonical" "$repo_root"; then
    patrolx_die "PATROLX_EVIDENCE_ROOT 必须位于仓库外：$canonical"
  fi
  printf '%s\n' "$canonical"
}

# 子进程只继承并校验 T003A 运行锁，禁止重新建锁形成自锁。
patrolx_require_run_lock() {
  local repo_root_raw="$1"
  if [ -z "${PATROLX_RUN_LOCK_FD:-}" ]; then
    patrolx_die "缺少运行锁 FD（PATROLX_RUN_LOCK_FD）；请通过 npm run e2e 或 build.py e2e 启动"
  fi
  case "$PATROLX_RUN_LOCK_FD" in
    ''|*[!0-9]*) patrolx_die "运行锁 FD 无效：$PATROLX_RUN_LOCK_FD" ;;
  esac
  if ! printf '%s' "${PATROLX_RUN_LOCK_TOKEN:-}" | grep -Eq '^[0-9a-f]{64}$'; then
    patrolx_die "缺少或无效的运行锁令牌（PATROLX_RUN_LOCK_TOKEN）"
  fi
  local lock_path="${PATROLX_RUN_LOCK_PATH:-}"
  if [ -z "$lock_path" ]; then
    patrolx_die "缺少运行锁文件路径（PATROLX_RUN_LOCK_PATH）"
  fi
  if [[ "$lock_path" != /* ]]; then
    patrolx_die "运行锁文件路径必须是绝对路径：$lock_path"
  fi
  local repo_root
  repo_root="$(cd "$repo_root_raw" && pwd -P)" || patrolx_die "无法解析仓库根目录：$repo_root_raw"
  if patrolx_is_inside_repo "$lock_path" "$repo_root"; then
    patrolx_die "运行锁文件必须位于仓库外：$lock_path"
  fi
  if [ ! -f "$lock_path" ]; then
    patrolx_die "运行锁文件不存在：$lock_path"
  fi
  if ! grep -Fq "$PATROLX_RUN_LOCK_TOKEN" "$lock_path"; then
    patrolx_die "运行锁令牌不匹配"
  fi
  if ! grep -Fq "$lock_path" "$lock_path"; then
    patrolx_die "运行锁文件路径不匹配"
  fi
}

# 工作树内无 .venv 时向上查找主仓库 .venv，避免回退到宿主机全局依赖。
patrolx_resolve_venv_python() {
  local root="$1"
  local candidate="$root/.venv/bin/python"
  if [ -x "$candidate" ]; then
    printf '%s\n' "$candidate"
    return 0
  fi
  local search_dir
  search_dir="$(dirname "$root")"
  while [ "$search_dir" != "/" ] && [ ! -x "$search_dir/.venv/bin/python" ]; do
    search_dir="$(dirname "$search_dir")"
  done
  candidate="$search_dir/.venv/bin/python"
  if [ ! -x "$candidate" ]; then
    patrolx_die "未找到可用的 .venv/bin/python，请先在仓库根执行 python build.py install"
  fi
  printf '%s\n' "$candidate"
}
