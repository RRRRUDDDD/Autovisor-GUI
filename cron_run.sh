#!/usr/bin/env bash
set -euo pipefail

export PATH="${HOME}/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:${PATH:-}"
export LANG="C.UTF-8"
export LC_ALL="C.UTF-8"
export PYTHONIOENCODING="utf-8"
# 非交互定时任务登录超时（秒），避免登录异常时挂死直到 MAX_RUNTIME 才被强杀
export AUTOVISOR_LOGIN_TIMEOUT="${AUTOVISOR_LOGIN_TIMEOUT:-120}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${PROJECT_DIR:-$SCRIPT_DIR}"
LOG_DIR="${LOG_DIR:-$PROJECT_DIR/logs}"
LOCK_FILE="${LOCK_FILE:-$LOG_DIR/autovisor_cron.lock}"
LOG_FILE="$LOG_DIR/cron_$(date +%F).log"
CRON_LOG_RETENTION_DAYS="${CRON_LOG_RETENTION_DAYS:-14}"
# 可选：单次运行最大超时（例如 "4h"），留空表示不限制
MAX_RUNTIME="${MAX_RUNTIME:-4h}"

# 在这里调整或补充 Autovisor.py 参数（按行添加即可）
AUTOVISOR_ARGS=(
  -l 60
)

UV_BIN="$(command -v uv || true)"
if [[ -z "$UV_BIN" ]]; then
  echo "未在 PATH 中找到 uv，请先安装或配置 PATH。" >&2
  exit 127
fi
XVFB_RUN_BIN="$(command -v xvfb-run || true)"

mkdir -p "$LOG_DIR"
cd "$PROJECT_DIR"

# 清理超过保留天数的 cron 日志，防止长期堆积
find "$LOG_DIR" -maxdepth 1 -name 'cron_*.log' -type f -mtime +"$CRON_LOG_RETENTION_DAYS" -delete

if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    echo "[$(date '+%F %T')] 上一次任务仍在运行，本次跳过。" >> "$LOG_FILE"
    exit 0
  fi
fi

{
  echo "========================================"
  echo "[$(date '+%F %T')] 开始执行 Autovisor: ${AUTOVISOR_ARGS[*]} ${*:-}"
  STATUS=0
  if [[ -n "$XVFB_RUN_BIN" ]]; then
    CMD=("$XVFB_RUN_BIN" -a "$UV_BIN" run --no-sync python Autovisor.py "${AUTOVISOR_ARGS[@]}" ${@+"$@"})
  else
    CMD=("$UV_BIN" run --no-sync python Autovisor.py "${AUTOVISOR_ARGS[@]}" ${@+"$@"})
  fi
  if [[ -n "$MAX_RUNTIME" ]] && command -v timeout >/dev/null 2>&1; then
    timeout -k 30s "$MAX_RUNTIME" "${CMD[@]}" || STATUS=$?
  else
    "${CMD[@]}" || STATUS=$?
  fi
  echo "[$(date '+%F %T')] 执行结束，退出码: $STATUS"
  exit "$STATUS"
} >> "$LOG_FILE" 2>&1
