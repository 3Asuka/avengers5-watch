"""DingTalk custom group robot webhook sender with HMAC-SHA256 signing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request
from typing import Any


def build_signed_webhook_url(
    webhook: str,
    secret: str | None = None,
    timestamp_ms: int | None = None,
) -> str:
    """Append timestamp and HMAC-SHA256 signature query params when secret is provided."""
    clean_webhook = webhook.strip()
    if not clean_webhook:
        raise ValueError("DINGTALK_WEBHOOK 不能为空")
    if not secret or not secret.strip():
        return clean_webhook

    ts = str(timestamp_ms if timestamp_ms is not None else round(time.time() * 1000))
    secret_bytes = secret.strip().encode("utf-8")
    string_to_sign = f"{ts}\n{secret.strip()}".encode("utf-8")
    hmac_code = hmac.new(secret_bytes, string_to_sign, digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))

    separator = "&" if "?" in clean_webhook else "?"
    return f"{clean_webhook}{separator}timestamp={ts}&sign={sign}"


def send_markdown(
    webhook: str,
    title: str,
    text: str,
    secret: str | None = None,
    at_all: bool = False,
    timeout: int = 12,
) -> dict[str, Any]:
    """Send a DingTalk Markdown message and verify errcode == 0."""
    target_url = build_signed_webhook_url(webhook, secret=secret)
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": title,
            "text": text,
        },
        "at": {
            "isAtAll": bool(at_all),
        },
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        target_url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")

    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"钉钉返回非 JSON 响应: {raw[:200]}") from exc

    if result.get("errcode") != 0:
        raise RuntimeError(f"钉钉推送失败 (errcode={result.get('errcode')}): {result.get('errmsg')}")
    return result
