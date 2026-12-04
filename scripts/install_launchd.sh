#!/usr/bin/env bash
set -euo pipefail

LABEL="com.avengers5watch.daily"
HOUR=10
MINUTE=0
PRINT_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --hour)
      HOUR="${2:-}"
      shift 2
      ;;
    --minute)
      MINUTE="${2:-}"
      shift 2
      ;;
    --print-only)
      PRINT_ONLY=1
      shift
      ;;
    -h|--help)
      cat <<'EOF'
用法: ./scripts/install_launchd.sh [--hour 10] [--minute 0] [--print-only]
  --hour        每日定时执行的小时 (0-23，默认 10)
  --minute      每日定时执行的分钟 (0-59，默认 0)
  --print-only  仅打印生成的 plist XML，不写入系统 LaunchAgents 也不加载
EOF
      exit 0
      ;;
    *)
      echo "[ERROR] 未知参数: $1" >&2
      exit 1
      ;;
  esac
done

if ! [[ "$HOUR" =~ ^[0-9]+$ ]] || (( HOUR < 0 || HOUR > 23 )); then
  echo "[ERROR] --hour 必须是 0 到 23 之间的整数" >&2
  exit 1
fi
if ! [[ "$MINUTE" =~ ^[0-9]+$ ]] || (( MINUTE < 0 || MINUTE > 59 )); then
  echo "[ERROR] --minute 必须是 0 到 59 之间的整数" >&2
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  echo "[ERROR] 未在 PATH 中找到 python3" >&2
  exit 1
fi

PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/$LABEL.plist"
LOG_FILE="$PROJECT_DIR/logs/launchd.log"

PLIST_CONTENT=$(cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${PROJECT_DIR}/main.py</string>
  </array>
  <key>WorkingDirectory</key>
  <string>${PROJECT_DIR}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>LANG</key>
    <string>en_US.UTF-8</string>
    <key>LC_ALL</key>
    <string>en_US.UTF-8</string>
    <key>PYTHONUTF8</key>
    <string>1</string>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>${HOUR}</integer>
    <key>Minute</key>
    <integer>${MINUTE}</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${LOG_FILE}</string>
  <key>StandardErrorPath</key>
  <string>${LOG_FILE}</string>
</dict>
</plist>
EOF
)

if (( PRINT_ONLY == 1 )); then
  printf '%s\n' "$PLIST_CONTENT"
  exit 0
fi

if [[ ! -f "$PROJECT_DIR/.env" ]] || grep -q "YOUR_TOKEN" "$PROJECT_DIR/.env"; then
  echo "[WARN] 检测到 .env 尚未配置真实 DINGTALK_WEBHOOK，请记得填写 .env 后再测试推送。" >&2
fi

mkdir -p "$PROJECT_DIR/logs" "$PLIST_DIR"
printf '%s\n' "$PLIST_CONTENT" > "$PLIST_PATH"

USER_DOMAIN="gui/$(id -u)"
launchctl bootout "$USER_DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$USER_DOMAIN" "$PLIST_PATH"

printf '[OK] 已安装 Mac 定时任务 (%02d:%02d 每日运行)\n' "$HOUR" "$MINUTE"
echo "  - Plist: $PLIST_PATH"
echo "  - 日志:  $LOG_FILE"
echo "  - 验证:  launchctl list $LABEL"
