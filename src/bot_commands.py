"""Interactive @bot command router for DingTalk Stream Mode queries."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from .detector import aggregate_report
from .fetchers import (
    fetch_douban,
    fetch_maoyan,
    fetch_maoyan_cinema_search,
    fetch_maoyan_day_cinemas,
    fetch_maoyan_midnight,
)
from .formatter import _build_v2_radar_url, _format_manual_links, format_dingtalk_markdown
from .models import STATUS_META, STATUS_PRESALE_OPEN, MidnightCinema, OnSaleCinema, SourceResult

AT_MENTION_RE = re.compile(r"^(?:@\S+\s*)+")
LEADING_VERB_RE = re.compile(r"^(?:请|帮我|查一下|查询|查|搜一下|搜索|搜|看看|看|有没有)\s*")
TRAILING_FILLER_RE = re.compile(
    r"\s*(?:放票了吗|开售了吗|开预售了吗|有票吗|排片|场次|吗|呢|\?|？)+$"
)
PREMIERE_DAY_KEYWORDS = {"首映", "12月16", "12月16日", "12-16", "12.16", "全部放票", "首映日"}

CATEGORY_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "杜比": ("dolby", "杜比"),
    "杜比影院": ("dolby",),
    "激光imax": ("imax_laser", "激光", "cola"),
    "imax": ("imax",),
    "cinity": ("cinity",),
    "led": ("cinity_led", "led"),
    "luxe": ("luxe", "cinity_laser"),
}


def load_premium_halls_json(path: Path) -> list[dict[str, Any]]:
    """Load curated 28-cinema Shanghai premium hall database from JSON."""
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def clean_command_text(raw_text: str) -> str:
    """Strip leading @mentions and surrounding whitespace from incoming message."""
    text = str(raw_text or "").strip()
    return AT_MENTION_RE.sub("", text).strip()


def _extract_cinema_keyword(cmd: str) -> str:
    kw = LEADING_VERB_RE.sub("", cmd).strip()
    kw = TRAILING_FILLER_RE.sub("", kw).strip()
    return kw or cmd


def _norm(text: str) -> str:
    return re.sub(r"[\s()（）【】[\]·\-_.，,。/]", "", str(text or "").lower())


def search_premium_halls(premium_halls: list[dict[str, Any]], keyword: str) -> list[dict[str, Any]]:
    """Search curated Shanghai premium halls by cinema name, mall, district, transit, or format."""
    norm_kw = _norm(keyword)
    if not norm_kw:
        return []

    synonym_tokens = CATEGORY_QUERY_SYNONYMS.get(norm_kw, ())
    hits: list[dict[str, Any]] = []
    for cinema in premium_halls:
        haystack_parts = [
            cinema.get("name", ""),
            cinema.get("brand", ""),
            cinema.get("landmark", ""),
            cinema.get("district", ""),
            cinema.get("address", ""),
            cinema.get("transit", ""),
            *(cinema.get("aliases") or []),
        ]
        for hall in cinema.get("halls") or []:
            haystack_parts.extend(
                [
                    hall.get("hall_name", ""),
                    hall.get("category", ""),
                    hall.get("format", ""),
                ]
            )
        haystack = _norm(" ".join(str(p) for p in haystack_parts))
        if norm_kw in haystack or any(tok in haystack for tok in synonym_tokens):
            hits.append(cinema)
    return hits


def _matches_onsale_keyword(cinema: OnSaleCinema | MidnightCinema, norm_kw: str) -> bool:
    haystack = _norm(" ".join([cinema.name, cinema.address, *cinema.hall_types]))
    if norm_kw in haystack:
        return True
    for tok in CATEGORY_QUERY_SYNONYMS.get(norm_kw, ()):
        if tok in haystack:
            return True
    return False


def filter_onsale_cinemas(
    cinemas: list[OnSaleCinema], keyword: str
) -> list[OnSaleCinema]:
    """Filter live Maoyan on-sale cinemas by keyword or format synonym."""
    norm_kw = _norm(keyword)
    if not norm_kw:
        return []
    return [c for c in cinemas if _matches_onsale_keyword(c, norm_kw)]


def _resolve_release_date(movie_cfg: dict[str, Any], prev_state: dict[str, Any]) -> str:
    pub_desc = str(prev_state.get("last_pub_desc") or "")
    match = re.search(r"(\d{4}-\d{2}-\d{2})", pub_desc)
    if match:
        return match.group(1)
    midnight_cfg = str(movie_cfg.get("midnight_date") or "").strip()
    if midnight_cfg == "2026-12-15":
        return "2026-12-16"
    return "2026-12-16"


def _format_help_reply(movie_cfg: dict[str, Any]) -> tuple[str, str]:
    movie_name = movie_cfg.get("name", "复仇者联盟5")
    links = _format_manual_links(movie_cfg)
    title = f"🤖《{movie_name}》机器人指令菜单"
    lines = [
        f"### 🤖《{movie_name}》主动查询指令菜单",
        "在群里 `@我` 并带上以下任意关键词即可实时查询：",
        "- **`预售`** / **`状态`**：实时查猫眼/豆瓣官方预售状态、上海 12/16 已开售影院数",
        "- **`零点场`** / **`12-15`**：实时查上海正在售票的零点场影院、票价与选座链接",
        "- **`大融城`** / **`上海影城`** / **`IMAX`** / **`杜比`** / **`首映`**：同时查该影院/制式**此刻是否放票** + 银幕硬件与黄金选座",
        "- **`攻略`**：查看上海 7 家王牌特效厅发烧友攻略 & 抢票渠道",
        "- **`雷达`** / **`30km`**：获取手机定位 30km 全城影院雷达链接",
        "",
        f"- **快速直达**：{links}",
    ]
    return title, "\n".join(lines)


def _format_radar_reply(movie_cfg: dict[str, Any]) -> tuple[str, str]:
    movie_name = movie_cfg.get("name", "复仇者联盟5")
    v2_url = _build_v2_radar_url(movie_cfg) or movie_cfg.get("links", {}).get("v2_radar", "")
    maoyan_url = movie_cfg.get("links", {}).get("maoyan", "")
    title = f"📍《{movie_name}》上海 30km 影院雷达"
    lines = [
        f"### 📍《{movie_name}》上海 30km 影院雷达",
        f"- **立即打开**：[点击进入 30km 定位雷达（已内置高德全城检索）]({v2_url})",
        "- **支持能力**：手机 GPS 实时定位 / 上海地标切换 / 5–30km 半径内全部普通+特效影院按**综合推荐 / 距离最近 / 特效顶配**排序。",
        "- **温馨提示**：若钉钉内置浏览器无法获取定位，可点页面右上角在系统默认浏览器打开，或直接点击页面顶部常用地标。",
        f"- **猫眼上海总选座页**：[点击直达猫眼选座列表]({maoyan_url})",
    ]
    return title, "\n".join(lines)


def _format_presale_overview_reply(
    movie_cfg: dict[str, Any],
    maoyan_res: SourceResult,
    douban_res: SourceResult,
    midnight_res: SourceResult,
    midnight_cinemas: list[MidnightCinema],
    midnight_date: str,
    day_res: SourceResult,
    day_total: int,
    day_cinemas: list[OnSaleCinema],
    rel_date: str,
) -> tuple[str, str]:
    movie_name = movie_cfg.get("name", "复仇者联盟5")
    report = aggregate_report(
        maoyan_res=maoyan_res,
        douban_res=douban_res,
        news_res=SourceResult(source="news_rss", ok=True, detail="ok"),
        news_items=[],
        midnight_res=midnight_res,
        midnight_cinemas=midnight_cinemas,
        midnight_date=midnight_date,
    )
    meta = STATUS_META.get(report.overall_status, {"label": report.overall_status, "emoji": "ℹ️"})
    links = _format_manual_links(movie_cfg)

    title = f"🎬《{movie_name}》实时查询：{meta['label']}"
    lines = [
        f"### {meta['emoji']}《{movie_name}》实时预售盘面",
        f"- **官方状态**：{meta['emoji']} {meta['label']}",
    ]
    if report.pub_desc or rel_date:
        lines.append(f"- **大陆档期**：{report.pub_desc or rel_date}")
    if report.wish_count is not None:
        lines.append(f"- **猫眼热度**：{report.wish_count:,} 人想看")

    if day_res.ok:
        flagships = [c for c in day_cinemas if c.is_flagship][:5]
        lines.append(f"- **上海 {rel_date} 放票**：已有 **{day_total} 家**影院开售")
        if flagships:
            sample = "、".join(f"{c.name}({c.price}元起)" for c in flagships[:3])
            lines.append(f"  - 特效厅代表：{sample}")
    else:
        lines.append(f"- **上海 {rel_date} 放票**：⚠️ {day_res.error}")

    if midnight_res.ok:
        lines.append(
            f"- **上海 {midnight_date} 零点场**：当前 **{len(midnight_cinemas)} 家**在售"
            + ("（持续盯防中，一开即推）" if not midnight_cinemas else "")
        )
    else:
        lines.append(f"- **上海零点场**：⚠️ {midnight_res.error}")

    lines.extend(
        [
            f"- **购票直达**：{links}",
            "- **手机购票提示**：微信搜「猫眼电影演出玩乐」小程序 / 支付宝搜「淘票票」小程序 / 「万达电影」App 直接搜片名选座最稳。",
            f"- **查询时间**：{report.checked_at}",
        ]
    )
    return title, "\n".join(lines)


def _format_onsale_line(c: OnSaleCinema | MidnightCinema, tag: str = "") -> str:
    prefix = f"{tag} " if tag else ""
    star = "⭐ " if c.is_flagship else ""
    halls = f"（{'/'.join(c.hall_types)}）" if c.hall_types else ""
    price = f"**{c.price}元起**" if c.price else "价格待定"
    seat_url = f"https://m.maoyan.com/shows/{c.cinema_id}"
    return (
        f"- {prefix}{star}**{c.name}**{halls} ｜ {price} ｜ "
        f"场次：`{c.show_times}` ｜ [猫眼选座]({seat_url})"
    )


def _format_keyword_lookup_reply(
    keyword: str,
    movie_cfg: dict[str, Any],
    premium_hits: list[dict[str, Any]],
    rel_date: str,
    day_res: SourceResult,
    day_total: int,
    day_cinemas: list[OnSaleCinema],
    search_res: SourceResult,
    search_cinemas: list[OnSaleCinema],
    midnight_date: str,
    midnight_res: SourceResult,
    midnight_cinemas: list[MidnightCinema],
) -> tuple[str, str]:
    movie_name = movie_cfg.get("name", "复仇者联盟5")
    links = _format_manual_links(movie_cfg)
    is_premiere_overview = _norm(keyword) in {_norm(k) for k in PREMIERE_DAY_KEYWORDS}

    if is_premiere_overview:
        matched_day = [c for c in day_cinemas if c.is_flagship] or day_cinemas
        matched_midnight = midnight_cinemas
    else:
        matched_day = filter_onsale_cinemas(day_cinemas, keyword)
        matched_midnight = [c for c in midnight_cinemas if _matches_onsale_keyword(c, _norm(keyword))]

    title = f"🔍《{movie_name}》查询「{keyword}」结果"
    lines = [
        f"### 🔍《{movie_name}》查询「{keyword}」",
        f"- **快速直达**：{links}",
    ]

    if search_res.ok and search_cinemas:
        onsale_ids = {c.cinema_id for c in day_cinemas}
        lines.extend(["", f"#### 🎯 猫眼上海影院直达（匹配「{keyword}」{len(search_cinemas)} 家）"])
        for c in search_cinemas[:6]:
            tag = "✅已确认首映开售" if c.cinema_id in onsale_ids else "🎫点选座查实时排片"
            lines.append(_format_onsale_line(c, tag=tag))

    lines.extend(["", f"#### 🎫 上海 {rel_date} 首映日抽样（全城共 {day_total} 家已开售）"])
    if not day_res.ok:
        lines.append(
            f"- ⏳ 排片全量接口暂限流（{day_res.error}），请直接点上方「猫眼选座」或用微信猫眼小程序查看。"
        )
    elif matched_day:
        label = "已开售精选影院" if is_premiere_overview else f"前排抽样命中 {len(matched_day)} 家"
        lines.append(f"- {label}：")
        for c in matched_day[:8]:
            lines.append(_format_onsale_line(c))
    else:
        lines.append(
            f"- 首映日已开售前排列表（全城 {day_total} 家）中暂未含「{keyword}」，可点上方影院直达或留意万达/SFC/百老汇小程序分批上架。"
        )

    lines.append("")
    lines.append(f"#### 🌙 {midnight_date} 零点场匹配（全城共 {len(midnight_cinemas)} 家）")
    if not midnight_res.ok:
        lines.append(f"- ⏳ 零点场暂未查到或接口限流（{midnight_res.error}）")
    elif matched_midnight:
        for c in matched_midnight[:6]:
            lines.append(_format_onsale_line(c, tag="🌙"))
    else:
        lines.append(f"- 暂未查到「{keyword}」的零点场排片")

    if premium_hits:
        lines.extend(["", f"#### 🏛️ 影厅硬件与黄金选座参考（命中 {len(premium_hits)} 家）"])
        for cinema in premium_hits[:5]:
            lines.append(f"**{cinema['name']}** `{cinema.get('district', '')}`")
            for hall in cinema.get("halls") or []:
                lines.append(
                    f"  - 🎬 {hall['hall_name']}（{hall['format']}）｜ 📐 {hall['screen_size']} ｜ 💺 {hall['golden_seats']}"
                )
            if cinema.get("transit"):
                lines.append(f"  - 🚇 {cinema['transit']}")
            if cinema.get("channels"):
                lines.append(f"  - 🎫 购票渠道：{' / '.join(cinema['channels'])}")

    return title, "\n".join(lines)


def handle_bot_command(
    raw_text: str,
    movie_cfg: dict[str, Any],
    cinemas_cfg: list[dict[str, Any]],
    premium_halls: list[dict[str, Any]],
    prev_state: dict[str, Any] | None = None,
    fetchers: dict[str, Callable[..., Any]] | None = None,
) -> tuple[str, str]:
    """Process an @bot query text and return (title, markdown_body)."""
    state = prev_state or {}
    cmd = clean_command_text(raw_text)
    low = cmd.lower()

    fns = {
        "maoyan": fetch_maoyan,
        "douban": fetch_douban,
        "midnight": fetch_maoyan_midnight,
        "day_cinemas": fetch_maoyan_day_cinemas,
        "cinema_search": fetch_maoyan_cinema_search,
        **(fetchers or {}),
    }

    if not cmd or low in {"帮助", "菜单", "指令", "功能", "help", "?", "？"}:
        return _format_help_reply(movie_cfg)

    if any(k in low for k in ("雷达", "30km", "定位", "附近", "地图")):
        return _format_radar_reply(movie_cfg)

    rel_date = _resolve_release_date(movie_cfg, state)

    if any(k in low for k in ("零点", "午夜", "12-15", "12.15", "12月15")):
        midnight_res, midnight_cinemas, midnight_date = fns["midnight"](
            movie_cfg, release_date=rel_date, cinemas_cfg=cinemas_cfg
        )
        maoyan_res = SourceResult(
            source="maoyan",
            ok=True,
            status=str(state.get("last_status") or STATUS_PRESALE_OPEN),
            detail="以零点场实时查询为准",
            release_date=rel_date,
        )
        douban_res = SourceResult(source="douban", ok=True, status=maoyan_res.status, detail="未查")
        report = aggregate_report(
            maoyan_res,
            douban_res,
            SourceResult(source="news_rss", ok=True, detail="未查"),
            [],
            midnight_res=midnight_res,
            midnight_cinemas=midnight_cinemas,
            midnight_date=midnight_date,
            prev_state=state,
        )
        return format_dingtalk_markdown(
            movie_cfg, cinemas_cfg, report, state, mode="midnight_alert", at_all=False
        )

    if low in {"攻略", "王牌", "影厅", "影院推荐", "指南", "特效厅", "推荐"} or "攻略" in low:
        maoyan_res = fns["maoyan"](movie_cfg)
        douban_res = SourceResult(
            source="douban",
            ok=True,
            status=maoyan_res.status,
            detail="以实时猫眼状态为准",
            release_date=maoyan_res.release_date or rel_date,
        )
        midnight_res, midnight_cinemas, midnight_date = fns["midnight"](
            movie_cfg,
            release_date=maoyan_res.release_date or rel_date,
            cinemas_cfg=cinemas_cfg,
        )
        report = aggregate_report(
            maoyan_res,
            douban_res,
            SourceResult(source="news_rss", ok=True, detail="未查"),
            [],
            midnight_res=midnight_res,
            midnight_cinemas=midnight_cinemas,
            midnight_date=midnight_date,
            prev_state=state,
        )
        return format_dingtalk_markdown(
            movie_cfg, cinemas_cfg, report, state, mode="full_guide", at_all=False
        )

    if low in {"预售", "状态", "查询", "查", "最新", "简报", "复联", "复联5", "预售状态"} or (
        "预售" in low and len(low) <= 8
    ):
        maoyan_res = fns["maoyan"](movie_cfg)
        douban_res = fns["douban"](movie_cfg)
        eff_rel = maoyan_res.release_date or douban_res.release_date or rel_date
        midnight_res, midnight_cinemas, midnight_date = fns["midnight"](
            movie_cfg, release_date=eff_rel, cinemas_cfg=cinemas_cfg
        )
        day_res, day_total, day_cinemas = fns["day_cinemas"](
            movie_cfg, eff_rel, cinemas_cfg=cinemas_cfg, max_pages=1
        )
        return _format_presale_overview_reply(
            movie_cfg=movie_cfg,
            maoyan_res=maoyan_res,
            douban_res=douban_res,
            midnight_res=midnight_res,
            midnight_cinemas=midnight_cinemas,
            midnight_date=midnight_date,
            day_res=day_res,
            day_total=day_total,
            day_cinemas=day_cinemas,
            rel_date=eff_rel,
        )

    # Smart cinema / mall / format / premiere-day lookup (max 1-2 lightweight calls)
    keyword = _extract_cinema_keyword(cmd)
    premium_hits = search_premium_halls(premium_halls, keyword)
    if _norm(keyword) in {_norm(k) for k in PREMIERE_DAY_KEYWORDS}:
        search_res = SourceResult(source="maoyan_search", ok=True, detail="总览模式")
        search_cinemas = []
    else:
        search_res, search_cinemas = fns["cinema_search"](
            movie_cfg, keyword, cinemas_cfg=cinemas_cfg
        )

    day_res, day_total, day_cinemas = fns["day_cinemas"](
        movie_cfg, rel_date, cinemas_cfg=cinemas_cfg, max_pages=1
    )
    midnight_res, midnight_cinemas, midnight_date = fns["midnight"](
        movie_cfg, release_date=rel_date, cinemas_cfg=cinemas_cfg
    )
    return _format_keyword_lookup_reply(
        keyword=keyword,
        movie_cfg=movie_cfg,
        premium_hits=premium_hits,
        rel_date=rel_date,
        day_res=day_res,
        day_total=day_total,
        day_cinemas=day_cinemas,
        search_res=search_res,
        search_cinemas=search_cinemas,
        midnight_date=midnight_date,
        midnight_res=midnight_res,
        midnight_cinemas=midnight_cinemas,
    )
