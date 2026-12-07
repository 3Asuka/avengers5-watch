#!/usr/bin/env python3
"""CLI entrypoint for the Avengers 5 presale monitor & Shanghai cinema guide bot."""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.config import load_cinemas_config, load_dotenv, load_movie_config
from src.detector import (
    StateStore,
    aggregate_report,
    decide_midnight_watch,
    decide_notification,
)
from src.dingtalk import send_markdown
from src.fetchers import fetch_douban, fetch_maoyan, fetch_maoyan_midnight, fetch_news_rss
from src.formatter import format_dingtalk_markdown
from src.models import (
    STATUS_PRESALE_OPEN,
    STATUS_RELEASED,
    STATUS_SCHEDULED,
    STATUS_UNSCHEDULED,
    DetectionReport,
    MidnightCinema,
    NewsItem,
    SourceResult,
)

TZ_SHANGHAI = timezone(timedelta(hours=8))
PROJECT_ROOT = Path(__file__).resolve().parent


def build_simulated_report(sim_status: str, movie_cfg: dict) -> DetectionReport:
    """Build deterministic synthetic results for offline testing (--simulate-status)."""
    now_str = datetime.now(TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
    news_items = [
        NewsItem(
            title=f"《{movie_cfg.get('name', '复仇者联盟5')}》模拟资讯：IMAX 零点场排片受关注",
            link=movie_cfg.get("links", {}).get("maoyan", ""),
            pub_date=now_str[5:16],
            source="模拟源",
        )
    ]
    news_res = SourceResult(source="news_rss", ok=True, detail="模拟资讯 1 条")

    if sim_status == "error":
        maoyan_res = SourceResult(
            source="maoyan",
            ok=False,
            error="模拟异常：疑似触发猫眼风控/返回非JSON内容",
        )
        douban_res = SourceResult(
            source="douban",
            ok=False,
            error="模拟异常：HTTP Error 403: Forbidden",
        )
        return aggregate_report(maoyan_res, douban_res, news_res, news_items, checked_at=now_str)

    if sim_status == "midnight_open":
        maoyan_res = SourceResult(
            source="maoyan",
            ok=True,
            status=STATUS_PRESALE_OPEN,
            detail="模拟 showst=4 | onSale=True | 2026-12-16 09:00中国大陆上映",
            release_date="2026-12-16",
            pub_desc="2026-12-16 09:00中国大陆上映",
            wish_count=1315000,
        )
        douban_res = SourceResult(
            source="douban",
            ok=True,
            status=STATUS_SCHEDULED,
            detail="模拟 is_released=False | 2026-12-16(中国大陆)",
            release_date="2026-12-16",
            pub_desc="2026-12-16(中国大陆)",
        )
        sim_midnight = [
            MidnightCinema(
                cinema_id=99999,
                name="寰映影城（静安大融城店）",
                price="139.0",
                address="静安区沪太路1111弄大融城1号楼3层",
                show_times="次日00:05",
                hall_types=["IMAX激光厅", "杜比影院"],
                play_date="2026-12-15",
                is_flagship=True,
            ),
            MidnightCinema(
                cinema_id=51,
                name="上海金逸影城（静安大悦城店）",
                price="89.9",
                address="静安区西藏北路166号大悦城南区10层",
                show_times="次日00:05",
                hall_types=[],
                play_date="2026-12-15",
                is_flagship=False,
            ),
        ]
        midnight_res = SourceResult(
            source="maoyan_midnight",
            ok=True,
            detail="2026-12-15 上海零点场已开售 2 家",
        )
        return aggregate_report(
            maoyan_res,
            douban_res,
            news_res,
            news_items,
            checked_at=now_str,
            midnight_res=midnight_res,
            midnight_cinemas=sim_midnight,
            midnight_date="2026-12-15",
            prev_state={},
        )

    rel_date = "2026-12-16" if sim_status != STATUS_UNSCHEDULED else ""
    pub_desc = "2026-12-16中国大陆上映" if sim_status != STATUS_UNSCHEDULED else ""
    showst_map = {
        STATUS_UNSCHEDULED: 0,
        STATUS_SCHEDULED: 1,
        STATUS_PRESALE_OPEN: 4,
        STATUS_RELEASED: 3,
    }
    showst = showst_map[sim_status]
    on_sale = sim_status in (STATUS_PRESALE_OPEN, STATUS_RELEASED)
    global_released = sim_status == STATUS_RELEASED

    maoyan_res = SourceResult(
        source="maoyan",
        ok=True,
        status=sim_status,
        detail=f"模拟 showst={showst} | onSale={on_sale} | {pub_desc or '未定档'}",
        release_date=rel_date,
        pub_desc=pub_desc,
        wish_count=1310000,
    )
    douban_res = SourceResult(
        source="douban",
        ok=True,
        status=sim_status,
        detail=f"模拟 is_released={global_released} | {pub_desc or '未定档'}",
        release_date=rel_date,
        pub_desc=pub_desc,
    )
    return aggregate_report(maoyan_res, douban_res, news_res, news_items, checked_at=now_str)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI flags."""
    parser = argparse.ArgumentParser(
        description="《复仇者联盟5》中国大陆预售监控 & 上海王牌特效厅钉钉推送机器人"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="仅执行检查并打印即将发送的 Markdown 与元数据，不推钉钉、不修改 state.json",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="强制输出/推送包含购票渠道与上海全部精选特效厅的完整攻略",
    )
    parser.add_argument(
        "--midnight",
        action="store_true",
        help="强制输出/推送上海零点场预售监测报告",
    )
    parser.add_argument(
        "--watch-midnight",
        action="store_true",
        help="静默轮询上海零点场：无新增变化时不发钉钉，一旦开售或新增零点场立即推送",
    )
    parser.add_argument(
        "--simulate-status",
        choices=[
            STATUS_UNSCHEDULED,
            STATUS_SCHEDULED,
            STATUS_PRESALE_OPEN,
            STATUS_RELEASED,
            "midnight_open",
            "error",
        ],
        help="离线模拟指定状态或数据源异常（常配合 --dry-run 使用）",
    )
    parser.add_argument(
        "--reset-state",
        action="store_true",
        help="清空本地 data/state.json 状态记录并退出",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=PROJECT_ROOT / "config",
        help="配置目录路径（默认：./config）",
    )
    return parser.parse_args(argv)


def _infer_release_date_for_watch(movie_cfg: dict, prev_state: dict) -> str:
    """Resolve release date from prev_state or movie_cfg.midnight_date without extra API calls."""
    pub_desc = str(prev_state.get("last_pub_desc") or "")
    match = re.search(r"(\d{4}-\d{2}-\d{2})", pub_desc)
    if match:
        return match.group(1)
    midnight_cfg = str(movie_cfg.get("midnight_date") or "").strip()
    if midnight_cfg:
        try:
            return (date.fromisoformat(midnight_cfg[:10]) + timedelta(days=1)).isoformat()
        except ValueError:
            pass
    return ""


def main(argv: list[str] | None = None) -> int:
    """Program main entrypoint."""
    args = parse_args(argv)
    load_dotenv(PROJECT_ROOT / ".env")

    state_store = StateStore(PROJECT_ROOT / "data" / "state.json")
    if args.reset_state:
        removed = state_store.reset()
        msg = "已删除本地状态文件" if removed else "本地状态文件不存在，无需清理"
        print(f"[INFO] {msg}: {state_store.path}")
        return 0

    movie_cfg = load_movie_config(args.config_dir / "movie.toml")
    cinemas = load_cinemas_config(args.config_dir / "cinemas.toml")
    if args.simulate_status == "midnight_open":
        prev_state = {"last_status": STATUS_PRESALE_OPEN, "last_alerted_status": STATUS_PRESALE_OPEN}
    elif args.simulate_status:
        prev_state = {}
    else:
        prev_state = state_store.load()

    if args.simulate_status:
        report = build_simulated_report(args.simulate_status, movie_cfg)
    elif args.watch_midnight:
        rel_date = _infer_release_date_for_watch(movie_cfg, prev_state)
        if not rel_date and not movie_cfg.get("midnight_date"):
            maoyan_res = fetch_maoyan(movie_cfg)
            rel_date = maoyan_res.release_date
        else:
            last_st = str(prev_state.get("last_status") or STATUS_PRESALE_OPEN)
            if last_st not in (STATUS_UNSCHEDULED, STATUS_SCHEDULED, STATUS_PRESALE_OPEN, STATUS_RELEASED):
                last_st = STATUS_PRESALE_OPEN
            maoyan_res = SourceResult(
                source="maoyan",
                ok=True,
                status=last_st,
                detail="静默零点场轮询（沿用主状态）",
                release_date=rel_date,
                pub_desc=str(prev_state.get("last_pub_desc") or ""),
            )
        douban_res = SourceResult(
            source="douban",
            ok=True,
            status=maoyan_res.status,
            detail="静默轮询模式未查",
        )
        news_res = SourceResult(source="news_rss", ok=True, detail="静默轮询模式未查")
        midnight_res, midnight_cinemas, midnight_date = fetch_maoyan_midnight(
            movie_cfg,
            release_date=rel_date,
            cinemas_cfg=cinemas,
            max_pages=2,
            include_release_day=False,
        )
        report = aggregate_report(
            maoyan_res,
            douban_res,
            news_res,
            [],
            midnight_res=midnight_res,
            midnight_cinemas=midnight_cinemas,
            midnight_date=midnight_date,
            prev_state=prev_state,
        )
    else:
        maoyan_res = fetch_maoyan(movie_cfg)
        douban_res = fetch_douban(movie_cfg)
        news_res, news_items = fetch_news_rss(movie_cfg)
        rel_date = maoyan_res.release_date or douban_res.release_date or ""
        midnight_res, midnight_cinemas, midnight_date = fetch_maoyan_midnight(
            movie_cfg,
            release_date=rel_date,
            cinemas_cfg=cinemas,
        )
        report = aggregate_report(
            maoyan_res,
            douban_res,
            news_res,
            news_items,
            midnight_res=midnight_res,
            midnight_cinemas=midnight_cinemas,
            midnight_date=midnight_date,
            prev_state=prev_state,
        )

    if args.watch_midnight:
        mode, at_all = decide_midnight_watch(report, prev_state)
    else:
        mode, at_all = decide_notification(
            report, prev_state, force_full=args.full, force_midnight=args.midnight
        )

    if mode == "skip":
        if not args.dry_run and not args.simulate_status:
            prev_err = int(prev_state.get("consecutive_midnight_errors") or 0)
            midnight_failed = report.midnight is not None and not report.midnight.ok
            if midnight_failed or prev_err != 0:
                state_store.save(report, mode="skip", prev_state=prev_state)
        err_msg = report.midnight.error if (report.midnight and not report.midnight.ok) else "none"
        print(
            f"[SKIP] {report.checked_at} | midnight_count={len(report.midnight_cinemas)} | "
            f"new=0 | err={err_msg}"
        )
        return 0
    title, markdown_text = format_dingtalk_markdown(
        movie_cfg=movie_cfg,
        cinemas=cinemas,
        report=report,
        prev_state=prev_state,
        mode=mode,
        at_all=at_all,
    )

    if args.dry_run:
        print("=== DRY RUN METADATA ===")
        print(f"checked_at:     {report.checked_at}")
        print(f"overall_status: {report.overall_status}")
        print(f"has_core_error: {report.has_core_error}")
        print(f"mode:           {mode}")
        print(f"isAtAll:        {at_all}")
        print(f"title:          {title}")
        print("\n=== DINGTALK MARKDOWN ===")
        print(markdown_text)
        return 0

    webhook = os.environ.get("DINGTALK_WEBHOOK", "").strip()
    secret = os.environ.get("DINGTALK_SECRET", "").strip() or None
    if not webhook or "YOUR_TOKEN" in webhook:
        print(
            "[ERROR] 未配置有效的 DINGTALK_WEBHOOK。请先复制 .env.example 为 .env 并填入钉钉机器人 Webhook。",
            file=sys.stderr,
        )
        return 1

    try:
        resp = send_markdown(
            webhook=webhook,
            title=title,
            text=markdown_text,
            secret=secret,
            at_all=at_all,
        )
    except Exception as exc:
        print(f"[ERROR] 钉钉消息推送失败: {exc}", file=sys.stderr)
        return 1

    if not args.simulate_status:
        state_store.save(report, mode=mode, prev_state=prev_state)

    print(
        f"[OK] {report.checked_at} | status={report.overall_status} | mode={mode} | "
        f"isAtAll={at_all} | dingtalk={resp}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
