#!/usr/bin/env bash
set -euo pipefail

LABEL="com.avengers5watch.midnight"
START_HOUR=9
END_HOUR=23
INTERVAL=120
PRINT_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --start-hour)
      START_HOUR="${2:-}"
      shift 2
      ;;
    --end-hour)
      END_HOUR="${2:-}"
      shift 2
      ;;
    --interval)
      INTERVAL="${2:-}"
      shift 2
      ;;
    --print-only)
      PRINT_ONLY=1
      shift
      ;;
    -h|--help)
      cat <<'EOF'
用法: ./scripts/install_midnight_watch.sh [--start-hour 9] [--end-hour 23] [--interval 120] [--print-only]
  --start-hour  白天开始轮询的小时 (0-23，默认 9)
  --end-hour    白天结束轮询的小时 (0-23，默认 23)
  --interval    轮询间隔分钟数，支持 30 | 60 | 120 | 180 | 240（默认 120，即每 2 小时 :05 运行）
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

if ! [[ "$START_HOUR" =~ ^[0-9]+$ ]] || (( START_HOUR < 0 || START_HOUR > 23 )); then
  echo "[ERROR] --start-hour 必须是 0 到 23 之间的整数" >&2
  exit 1
fi
if ! [[ "$END_HOUR" =~ ^[0-9]+$ ]] || (( END_HOUR < START_HOUR || END_HOUR > 23 )); then
  echo "[ERROR] --end-hour 必须是 ${START_HOUR} 到 23 之间的整数" >&2
  exit 1
fi
HOUR_STEP=1
MINUTES=(5)
case "$INTERVAL" in
  30)
    HOUR_STEP=1
    MINUTES=(5 35)
    ;;
  60)
    HOUR_STEP=1
    MINUTES=(5)
    ;;
  120)
    HOUR_STEP=2
    MINUTES=(5)
    ;;
  180)
    HOUR_STEP=3
    MINUTES=(5)
    ;;
  240)
    HOUR_STEP=4
    MINUTES=(5)
    ;;
  *)
    echo "[ERROR] --interval 仅支持 30 | 60 | 120 | 180 | 240" >&2
    exit 1
    ;;
esac

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
  echo "[ERROR] 未在 PATH 中找到 python3" >&2
  exit 1
fi

PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/$LABEL.plist"
LOG_FILE="$PROJECT_DIR/logs/launchd_midnight.log"

CALENDAR_ITEMS=""
LAST_HOUR=$START_HOUR
RUN_COUNT=0
for (( h=START_HOUR; h<=END_HOUR; h+=HOUR_STEP )); do
  LAST_HOUR=$h
  for m in "${MINUTES[@]}"; do
    RUN_COUNT=$((RUN_COUNT + 1))
    CALENDAR_ITEMS+="    <dict>
      <key>Hour</key>
      <integer>${h}</integer>
      <key>Minute</key>
      <integer>${m}</integer>
    </dict>
"
  done
done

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
    <string>--watch-midnight</string>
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
  <array>
${CALENDAR_ITEMS}  </array>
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

LAST_MINUTE="${MINUTES[${#MINUTES[@]}-1]}"
printf '[OK] 已安装白天零点场静默轮询任务 (%02d:05–%02d:%02d，每 %s 分钟一次，共 %d 次/天)\n' "$START_HOUR" "$LAST_HOUR" "$LAST_MINUTE" "$INTERVAL" "$RUN_COUNT"
echo "  - Plist: $PLIST_PATH"
echo "  - 日志:  $LOG_FILE"
echo "  - 验证:  launchctl list $LABEL"
