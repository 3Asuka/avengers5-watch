#!/usr/bin/env python3
"""DingTalk Stream Mode daemon for bidirectional @bot active queries."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any

from src.bot_commands import handle_bot_command, load_premium_halls_json
from src.config import load_cinemas_config, load_dotenv, load_movie_config
from src.detector import StateStore

PROJECT_ROOT = Path(__file__).resolve().parent


def setup_logger() -> logging.Logger:
    """Configure console logger for launchd / interactive runs."""
    logger = logging.getLogger("avengers5.streambot")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger


def run_command_once(raw_text: str, config_dir: Path) -> tuple[str, str]:
    """Load latest local config/state and execute one @bot query synchronously."""
    movie_cfg = load_movie_config(config_dir / "movie.toml")
    cinemas_cfg = load_cinemas_config(config_dir / "cinemas.toml")
    premium_halls = load_premium_halls_json(PROJECT_ROOT / "docs" / "data" / "shanghai_halls.json")
    prev_state = StateStore(PROJECT_ROOT / "data" / "state.json").load()
    return handle_bot_command(
        raw_text=raw_text,
        movie_cfg=movie_cfg,
        cinemas_cfg=cinemas_cfg,
        premium_halls=premium_halls,
        prev_state=prev_state,
    )


def run_stream_server(client_id: str, client_secret: str, config_dir: Path, logger: logging.Logger) -> None:
    """Start DingTalk Stream Mode WebSocket long-connection client."""
    import dingtalk_stream
    from dingtalk_stream import AckMessage

    class AvengersChatbotHandler(dingtalk_stream.ChatbotHandler):
        def __init__(self, bot_logger: logging.Logger) -> None:
            super().__init__()
            self.logger = bot_logger

        async def process(self, callback: dingtalk_stream.CallbackMessage) -> tuple[str, str]:
            incoming = dingtalk_stream.ChatbotMessage.from_dict(callback.data)
            text_parts: list[str] = []
            try:
                text_parts = incoming.get_text_list() or []
            except Exception:
                if incoming.text and incoming.text.content:
                    text_parts = [incoming.text.content]

            raw_text = " ".join(str(p) for p in text_parts).strip()
            sender = incoming.sender_nick or incoming.sender_id or "用户"
            self.logger.info("收到 @消息 [%s]: %s", sender, raw_text or "<空>")

            try:
                title, markdown_body = await asyncio.to_thread(
                    run_command_once, raw_text, config_dir
                )
            except Exception as exc:
                self.logger.exception("处理指令失败: %s", exc)
                title = "⚠️ 查询执行出错"
                markdown_body = f"### ⚠️ 查询执行出错\n- 原因：{exc}\n- 请稍后重试或输入 `帮助` 查看支持指令。"

            await asyncio.to_thread(self.reply_markdown, title, markdown_body, incoming)
            self.logger.info("已回复 [%s]: %s", sender, title)
            return AckMessage.STATUS_OK, "OK"

    credential = dingtalk_stream.Credential(client_id, client_secret)
    client = dingtalk_stream.DingTalkStreamClient(credential)
    client.register_callback_handler(
        dingtalk_stream.ChatbotMessage.TOPIC, AvengersChatbotHandler(logger)
    )
    logger.info("正在建立钉钉 Stream 模式长连接（@机器人主动查询服务启动）...")
    client.start_forever()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="《复仇者联盟5》钉钉 Stream 模式双向 @机器人 查询服务"
    )
    parser.add_argument(
        "--simulate-cmd",
        type=str,
        default=None,
        help="本地模拟群内 @机器人 提问文本（实时查接口并打印回复 Markdown，无需钉钉凭证）",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=PROJECT_ROOT / "config",
        help="配置目录路径（默认：./config）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    load_dotenv(PROJECT_ROOT / ".env")
    logger = setup_logger()

    if args.simulate_cmd is not None:
        title, body = run_command_once(args.simulate_cmd, args.config_dir)
        print(f"=== SIMULATED REPLY TITLE ===\n{title}\n")
        print(f"=== SIMULATED REPLY MARKDOWN ===\n{body}")
        return 0

    client_id = os.environ.get("DINGTALK_CLIENT_ID", "").strip()
    client_secret = os.environ.get("DINGTALK_CLIENT_SECRET", "").strip()
    if (
        not client_id
        or not client_secret
        or "YOUR_" in client_id
        or "YOUR_" in client_secret
    ):
        print(
            "[ERROR] 未配置有效的 DINGTALK_CLIENT_ID / DINGTALK_CLIENT_SECRET。\n"
            "请在钉钉开放平台创建企业内部应用机器人（开启 Stream 模式），并将 Client ID (AppKey) "
            "与 Client Secret (AppSecret) 填入 .env。",
            file=sys.stderr,
        )
        return 1

    run_stream_server(client_id, client_secret, args.config_dir, logger)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
