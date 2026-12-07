"""DingTalk Markdown message formatter for daily brief, full guide, and explicit error alerts."""

from __future__ import annotations

import os
import urllib.parse
from datetime import date, datetime
from typing import Any

from .models import (
    STATUS_META,
    STATUS_PRESALE_OPEN,
    STATUS_RELEASED,
    DetectionReport,
    MidnightCinema,
)


def _format_countdown(release_date_str: str, checked_at: str) -> str:
    """Compute countdown text from checked_at date to mainland release date."""
    if not release_date_str:
        return ""
    try:
        rel_day = date.fromisoformat(release_date_str[:10])
        today = datetime.strptime(checked_at[:10], "%Y-%m-%d").date()
    except ValueError:
        return ""
    delta = (rel_day - today).days
    if delta > 0:
        return f"距上映还有 **{delta} 天**"
    if delta == 0:
        return "**今日上映！**"
    return f"已上映 **{abs(delta)} 天**"


def _format_wish_line(report: DetectionReport, prev_state: dict[str, Any]) -> str:
    """Format Maoyan wish count with optional delta vs previous run."""
    if report.wish_count is None:
        return ""
    wish = report.wish_count
    prev_wish = prev_state.get("last_wish")
    delta_txt = ""
    if isinstance(prev_wish, int) and prev_wish > 0:
        diff = wish - prev_wish
        if diff > 0:
            delta_txt = f"（较上次 +{diff:,}）"
        elif diff < 0:
            delta_txt = f"（较上次 {diff:,}）"
    return f"{wish:,} 人想看{delta_txt}"


def _build_v2_radar_url(movie_cfg: dict[str, Any]) -> str:
    """Build V2 LBS radar URL, optionally attaching AMAP_WEB_KEY as client-only #hash."""
    links = movie_cfg.get("links", {})
    base_url = str(links.get("v2_radar") or "").strip()
    if not base_url:
        return ""
    base_url = base_url.split("#", 1)[0]
    amap_key = os.environ.get("AMAP_WEB_KEY", "").strip()
    if amap_key and "YOUR_" not in amap_key:
        return f"{base_url}#amap_key={urllib.parse.quote(amap_key, safe='')}"
    return base_url


def _format_manual_links(movie_cfg: dict[str, Any]) -> str:
    """Format one-click manual verification & purchase links."""
    links = movie_cfg.get("links", {})
    items: list[str] = []
    v2_url = _build_v2_radar_url(movie_cfg)
    if v2_url:
        items.append(f"[📍附近30km影院雷达]({v2_url})")
    if links.get("maoyan"):
        items.append(f"[猫眼影片页]({links['maoyan']})")
    if links.get("taopiaopiao"):
        items.append(f"[淘票票首页]({links['taopiaopiao']})")
    if links.get("douban"):
        items.append(f"[豆瓣条目]({links['douban']})")
    if links.get("cinema_guide"):
        items.append(f"[高亮影厅指南]({links['cinema_guide']})")
    return " ｜ ".join(items)


def _format_source_health(report: DetectionReport) -> list[str]:
    """Build transparent per-source diagnostic lines."""
    sources: list[tuple[str, Any]] = [
        ("猫眼", report.maoyan),
        ("豆瓣", report.douban),
    ]
    if report.midnight is not None:
        sources.append(("零点场", report.midnight))
    sources.append(("资讯RSS", report.news))

    lines: list[str] = []
    for label, res in sources:
        icon = "✅" if res.ok else "❌"
        msg = res.detail if res.ok else res.error
        lines.append(f"- {icon} **{label}**：{msg}")
    return lines


def _format_midnight_item(c: MidnightCinema, is_new: bool = False) -> str:
    """Format one midnight screening cinema bullet."""
    badges = f"{'🆕 ' if is_new else ''}{'⭐ ' if c.is_flagship else ''}"
    price_txt = f"**{c.price}元起**" if c.price else "价格待定"
    halls_txt = f"（{'/'.join(c.hall_types)}）" if c.hall_types else ""
    seat_url = f"https://m.maoyan.com/shows/{c.cinema_id}"
    addr_txt = f" ｜ {c.address}" if c.address else ""
    return (
        f"- {badges}**{c.name}**{halls_txt} ｜ {price_txt} ｜ "
        f"场次：`{c.show_times}` ｜ [猫眼选座]({seat_url}){addr_txt}"
    )


def _format_midnight_section(
    report: DetectionReport, max_items: int = 15, only_new: bool = False
) -> list[str]:
    """Build midnight premiere screening summary and cinema bullets."""
    if report.midnight is not None and not report.midnight.ok:
        return [f"- ⚠️ 零点场监测异常：{report.midnight.error}"]

    new_ids = {c.cinema_id for c in report.new_midnight_cinemas}
    items = list(report.new_midnight_cinemas if only_new else report.midnight_cinemas)
    if not items:
        day_label = report.midnight_date or "首映前夜"
        return [f"- ⏳ 暂未监测到 {day_label} 零点场排片（持续盯防中）"]

    items.sort(key=lambda c: (c.cinema_id not in new_ids, not c.is_flagship))
    lines = [_format_midnight_item(c, is_new=(c.cinema_id in new_ids)) for c in items[:max_items]]
    if len(items) > max_items:
        lines.append(f"- ...其余 {len(items) - max_items} 家可在上方猫眼选座列表查看")
    return lines


def _format_news_section(report: DetectionReport, limit: int = 3) -> list[str]:
    """Build recent news digest bullets."""
    if not report.news.ok:
        return [f"- ⚠️ 资讯抓取异常：{report.news.error}"]
    if not report.news_items:
        return ["- 暂无最新相关报道"]

    lines: list[str] = []
    for item in report.news_items[:limit]:
        meta_parts = [p for p in (item.pub_date, item.source) if p]
        meta = f"（{' · '.join(meta_parts)}）" if meta_parts else ""
        if item.link:
            lines.append(f"- [{item.title}]({item.link}){meta}")
        else:
            lines.append(f"- {item.title}{meta}")
    return lines


def _format_ticket_channels(movie_cfg: dict[str, Any]) -> list[str]:
    """Build purchase channel guidance lines."""
    channels = movie_cfg.get("ticket_channels", [])
    lines: list[str] = []
    for idx, ch in enumerate(channels, start=1):
        name = ch.get("name", "")
        prio = ch.get("priority", "")
        tip = ch.get("tip", "")
        badge = f"（{prio}）" if prio else ""
        lines.append(f"- **{idx}. {name}**{badge}：{tip}")
    return lines


def _format_cinemas_section(cinemas: list[dict[str, Any]]) -> list[str]:
    """Build enthusiast hardware & golden-seat guide for configured Shanghai cinemas."""
    lines: list[str] = []
    for idx, c in enumerate(cinemas, start=1):
        name = c.get("name", "")
        district = c.get("district", "")
        hall = c.get("hall", "")
        fmt = c.get("format", "")
        screen = c.get("screen_size", "")
        audio = c.get("audio", "")
        seats = c.get("golden_seats", "")
        transit = c.get("transit", "")
        channels = " / ".join(c.get("channels", []))
        highlight = c.get("highlight", "")

        header = f"**{idx}. {name}**"
        if district:
            header += f" `{district}`"
        lines.append(header)
        lines.append(f"  - 🎬 **影厅/制式**：{hall}（{fmt}）")
        if screen:
            lines.append(f"  - 📐 **银幕规模**：{screen}")
        if audio:
            lines.append(f"  - 🔊 **音响配置**：{audio}")
        if seats:
            lines.append(f"  - 💺 **黄金选座**：{seats}")
        if channels:
            lines.append(f"  - 🎫 **购票入口**：{channels}")
        if transit:
            lines.append(f"  - 🚇 **交通**：{transit}")
        if highlight:
            lines.append(f"  - 💡 **亮点**：{highlight}")
        lines.append("")
    return lines


def format_dingtalk_markdown(
    movie_cfg: dict[str, Any],
    cinemas: list[dict[str, Any]],
    report: DetectionReport,
    prev_state: dict[str, Any],
    mode: str,
    at_all: bool,
) -> tuple[str, str]:
    """Render (title, markdown_text) according to notification mode."""
    movie_name = movie_cfg.get("name", "复仇者联盟5")
    alias = movie_cfg.get("alias", movie_name)
    city = movie_cfg.get("city_name", "上海")
    meta = STATUS_META.get(report.overall_status, {"label": report.overall_status, "emoji": "ℹ️"})
    status_line = f"{meta['emoji']} {meta['label']}"
    countdown = _format_countdown(report.release_date, report.checked_at)
    wish_line = _format_wish_line(report, prev_state)
    manual_links = _format_manual_links(movie_cfg)
    v2_url = _build_v2_radar_url(movie_cfg)

    lines: list[str] = []

    if mode == "error_alert":
        title = f"⚠️《{movie_name}》预售监控数据源异常（请手动核对）"
        lines.extend(
            [
                f"### ⚠️《{movie_name}》预售监控异常告警",
                f"> 检测时间：{report.checked_at}  ",
                "> **重要提醒：主数据源抓取失败，未确认“未开预售”，请点击下方入口手动核实！**",
                "",
                "#### 异常原因",
            ]
        )
        for err in report.errors:
            lines.append(f"- ❌ {err}")
        lines.extend(
            [
                "",
                "#### 各数据源状态",
                *_format_source_health(report),
                "",
                "#### 一键手动核对 & 购票直达",
                f"- {manual_links}",
                *(
                    [f"- [📍 附近30km影院雷达（直连定位找影院）]({v2_url})"]
                    if v2_url
                    else []
                ),
                "",
                "#### 最新相关资讯（仅供参考，请区分北美与大陆档期）",
                *_format_news_section(report, limit=3),
            ]
        )
        return title, "\n".join(lines)

    if mode == "midnight_alert":
        total_cnt = len(report.midnight_cinemas)
        new_cnt = len(report.new_midnight_cinemas)
        new_suffix = f"，新增 {new_cnt} 家" if new_cnt else ""
        title = (
            f"🌙《{movie_name}》{city}零点场开售提醒（共 {total_cnt} 家{new_suffix}）"
            if total_cnt > 0
            else f"🌙《{movie_name}》{city}零点场监测：暂未开启（持续盯防中）"
        )
        lines.append(f"### 🌙《{alias}》{city}零点场开售监测")
        if at_all:
            lines.append("> **@所有人 零点场已开启/新增王牌特效厅放票！**  ")
        lines.append(
            f"- **零点场状态**：共 **{total_cnt} 家**已开售（目标日期：`{report.midnight_date or '2026-12-15'}`{f'，本次新增 **{new_cnt} 家**' if new_cnt else ''}）"
        )
        lines.append(f"- **快速直达**：{manual_links}")
        lines.append(
            f"- **手机抢票路径**：推荐直接打开 **微信「猫眼电影演出玩乐」小程序 / 支付宝「淘票票」小程序 / 「万达电影」App** 搜《{movie_name}》→ 顶部日期切 **`{report.midnight_date or '12月15日'}`** 抢零点场（钉钉内直接点链接若被限制，点右上角用系统浏览器打开）。"
        )
        lines.append(f"- **检测时间**：{report.checked_at}")

        if report.new_midnight_cinemas:
            lines.extend(
                [
                    "",
                    "#### 🆕 本次新增零点场影院",
                    *_format_midnight_section(report, max_items=15, only_new=True),
                ]
            )

        lines.extend(
            [
                "",
                f"#### 🎬 当前{city}已开零点场影院一览（特效厅优先）",
                *_format_midnight_section(report, max_items=20, only_new=False),
                "",
                "#### 📡 数据源健康度",
                *_format_source_health(report),
            ]
        )
        return title, "\n".join(lines)

    if mode in ("alert_full", "full_guide"):
        if report.overall_status in (STATUS_PRESALE_OPEN, STATUS_RELEASED):
            title = f"🚨《{movie_name}》{meta['label']}｜{city}王牌影厅攻略"
            header_title = f"### {meta['emoji']}《{alias}》{meta['label']}"
        elif mode == "alert_full":
            title = f"🔔《{movie_name}》状态变更：{meta['label']}"
            header_title = f"### 🔔《{alias}》状态变更提醒"
        else:
            title = f"🎬《{movie_name}》{city}王牌特效厅完整攻略预览"
            header_title = f"### 🎬《{alias}》完整监控简报 & {city}王牌厅攻略"

        lines.append(header_title)
        if at_all:
            lines.append("> **@所有人 状态已触发强提醒！**  ")
        lines.append(f"- **当前状态**：{status_line}")
        if report.pub_desc or report.release_date:
            rel_txt = report.pub_desc or report.release_date
            if countdown:
                rel_txt = f"{rel_txt}（{countdown}）"
            lines.append(f"- **档期信息**：{rel_txt}")
        if wish_line:
            lines.append(f"- **猫眼热度**：{wish_line}")
        if report.news_hint:
            lines.append(f"- **资讯线索**：{report.news_hint}")
        lines.append(f"- **检测时间**：{report.checked_at}")

        lines.extend(
            [
                "",
                "---",
                "#### 🎫 购票渠道与抢票建议",
                f"- **直达入口**：{manual_links}",
                *(
                    [f"- **📍 附近30km全城雷达**：[点击按当前定位排序全城影院]({v2_url})"]
                    if v2_url
                    else []
                ),
                *_format_ticket_channels(movie_cfg),
                "",
                "---",
                f"#### 🏛️ {city}精选 {len(cinemas)} 家王牌特效厅攻略",
                f"> 硬件参数参考 [高亮影厅指南]({movie_cfg.get('cinema_guide_url', 'https://cinema.gaoliang.me/')})，点击站点可看 3D 座位坡度与视角模拟。",
                "",
                *_format_cinemas_section(cinemas),
                *(
                    [
                        "---",
                        f"#### 🌙 {city}零点场实时监测（{report.midnight_date or '首映前夜'}）",
                        *_format_midnight_section(report, max_items=10),
                        "",
                    ]
                    if report.midnight is not None
                    else []
                ),
                "---",
                "#### 📡 数据源状态与最新动态",
                *_format_source_health(report),
                "",
                *_format_news_section(report, limit=3),
            ]
        )
        return title, "\n".join(lines)

    # Default: daily_brief
    title = f"🎬《{movie_name}》每日预售简报｜{meta['label']}"
    lines.extend(
        [
            f"### {meta['emoji']}《{movie_name}》每日预售简报",
            f"- **预售状态**：{status_line}",
        ]
    )
    if report.pub_desc or report.release_date:
        rel_txt = report.pub_desc or report.release_date
        if countdown:
            rel_txt = f"{rel_txt}（{countdown}）"
        lines.append(f"- **大陆档期**：{rel_txt}")
    if wish_line:
        lines.append(f"- **猫眼热度**：{wish_line}")
    if report.news_hint:
        lines.append(f"- **📢 资讯线索（待平台确认）**：{report.news_hint}")

    if v2_url:
        lines.append(
            f"- **📍 手机定位查周边**：[点击打开《{movie_name}》30km 影院雷达]({v2_url})（支持推荐/距离排序与购票入口）"
        )

    lines.extend(
        [
            f"- **快速核对/购票**：{manual_links}",
            f"- **检测时间**：{report.checked_at}",
            *(
                [
                    "",
                    f"#### 🌙 {city}零点场实时监测（共 {len(report.midnight_cinemas)} 家）",
                    *_format_midnight_section(report, max_items=8),
                ]
                if report.midnight is not None
                else []
            ),
            "",
            "#### 📰 最新动态（已自动过滤北美/早鸟误报）",
            *_format_news_section(report, limit=3),
            "",
            "#### 📡 数据源健康度",
            *_format_source_health(report),
            "",
            (
                f"> 正式预售已开启，可直接点击上方入口选座购票，或运行 `python3 main.py --full` 查看{city} {len(cinemas)} 家王牌特效厅黄金选座攻略。"
                if report.overall_status in (STATUS_PRESALE_OPEN, STATUS_RELEASED)
                else f"> 一旦监测到**开启正式预售**，将立即 `@所有人` 推送{city} {len(cinemas)} 家王牌特效厅黄金选座与完整抢票攻略。"
            ),
        ]
    )
    return title, "\n".join(lines)
