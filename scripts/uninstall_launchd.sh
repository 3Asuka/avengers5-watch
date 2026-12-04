#!/usr/bin/env bash
set -euo pipefail

USER_DOMAIN="gui/$(id -u)"

for LABEL in "com.avengers5watch.daily" "com.avengers5watch.midnight" "com.avengers5watch.streambot"; do
  PLIST_PATH="$HOME/Library/LaunchAgents/$LABEL.plist"
  launchctl bootout "$USER_DOMAIN/$LABEL" 2>/dev/null || true
  if [[ -f "$PLIST_PATH" ]]; then
    rm -f "$PLIST_PATH"
    echo "[OK] 已停止并删除定时/常驻任务: $PLIST_PATH"
  else
    echo "[INFO] 未找到任务配置文件: $PLIST_PATH"
  fi
done
