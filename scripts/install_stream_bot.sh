#!/usr/bin/env bash
set -euo pipefail

LABEL="com.avengers5watch.streambot"
PRINT_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --print-only)
      PRINT_ONLY=1
      shift
      ;;
    -h|--help)
      cat <<'EOF'
用法: ./scripts/install_stream_bot.sh [--print-only]
  安装并启动钉钉 Stream 模式 @机器人常驻监听服务 (Mac launchd KeepAlive)。
  前置条件：已运行 uv venv .venv && uv pip install dingtalk-stream，且 .env 已填真实 DINGTALK_CLIENT_ID / DINGTALK_CLIENT_SECRET。
EOF
      exit 0
      ;;
    *)
      echo "[ERROR] 未知参数: $1" >&2
      exit 1
      ;;
  esac
done

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_PYTHON="$PROJECT_DIR/.venv/bin/python"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$PLIST_DIR/$LABEL.plist"
LOG_FILE="$PROJECT_DIR/logs/launchd_streambot.log"

PLIST_CONTENT=$(cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${VENV_PYTHON}</string>
    <string>${PROJECT_DIR}/bot_server.py</string>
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
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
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

if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "[ERROR] 未找到虚拟环境解释器: $VENV_PYTHON" >&2
  exit 1
fi

if [[ ! -f "$PROJECT_DIR/.env" ]] || ! grep -Eq "^DINGTALK_CLIENT_ID=[^#[:space:]]+" "$PROJECT_DIR/.env" || grep -q "YOUR_APP_KEY" "$PROJECT_DIR/.env"; then
  echo "[ERROR] .env 尚未配置有效的 DINGTALK_CLIENT_ID / DINGTALK_CLIENT_SECRET，已阻止加载 launchd 以免崩溃循环。" >&2
  exit 1
fi

if ! grep -Eq "^DINGTALK_CLIENT_SECRET=[^#[:space:]]+" "$PROJECT_DIR/.env" || grep -q "YOUR_APP_SECRET" "$PROJECT_DIR/.env"; then
  echo "[ERROR] .env 尚未配置有效的 DINGTALK_CLIENT_SECRET，已阻止加载 launchd。" >&2
  exit 1
fi

mkdir -p "$PROJECT_DIR/logs" "$PLIST_DIR"
printf '%s\n' "$PLIST_CONTENT" > "$PLIST_PATH"

USER_DOMAIN="gui/$(id -u)"
launchctl bootout "$USER_DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$USER_DOMAIN" "$PLIST_PATH"

echo "[OK] 已安装并启动钉钉 Stream @机器人常驻服务"
echo "  - Plist: $PLIST_PATH"
echo "  - 日志:  $LOG_FILE"
echo "  - 验证:  launchctl list $LABEL"
