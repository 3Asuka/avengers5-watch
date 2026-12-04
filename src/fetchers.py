"""Fetchers and pure response parsers for Maoyan, Douban, and Google News RSS."""

from __future__ import annotations

import email.utils
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

from .models import (
    STATUS_PRESALE_OPEN,
    STATUS_RELEASED,
    STATUS_SCHEDULED,
    STATUS_UNSCHEDULED,
    NewsItem,
    SourceResult,
)

TZ_SHANGHAI = timezone(timedelta(hours=8))

DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)


def _build_opener() -> urllib.request.OpenerDirector:
    """Build URL opener honoring HTTP(S)_PROXY env vars loaded at runtime."""
    proxies: dict[str, str] = {}
    for scheme in ("http", "https"):
        val = os.environ.get(f"{scheme.upper()}_PROXY") or os.environ.get(f"{scheme}_proxy")
        if val:
            proxies[scheme] = val
    if proxies:
        return urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    return urllib.request.build_opener()


def _http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 12) -> str:
    """Perform HTTP GET and return decoded UTF-8 text."""
    req = urllib.request.Request(url, headers=headers or {"User-Agent": DESKTOP_UA})
    opener = _build_opener()
    with opener.open(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status >= 400:
            raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
        return resp.read().decode("utf-8", errors="replace")


def parse_maoyan_payload(
    payload_text: str,
    expected_id: int | None = None,
    source_name: str = "maoyan",
) -> SourceResult:
    """Parse Maoyan detailmovie or asgard v5 JSON response into SourceResult."""
    stripped = payload_text.lstrip()
    if not stripped or stripped.startswith("<"):
        return SourceResult(
            source=source_name,
            ok=False,
            error="疑似触发猫眼风控/返回非JSON内容",
        )
    try:
        data = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        return SourceResult(source=source_name, ok=False, error=f"猫眼 JSON 解析失败: {exc}")

    if not isinstance(data, dict):
        return SourceResult(source=source_name, ok=False, error="猫眼响应格式异常（非对象）")

    movie = data.get("detailMovie")
    if not isinstance(movie, dict):
        nested = data.get("data")
        if isinstance(nested, dict):
            movie = nested.get("movie")

    if not isinstance(movie, dict) or not movie:
        return SourceResult(source=source_name, ok=False, error="猫眼响应缺少影片详情字段")

    movie_id = movie.get("id")
    if expected_id is not None and movie_id is not None:
        try:
            if int(movie_id) != int(expected_id):
                return SourceResult(
                    source=source_name,
                    ok=False,
                    error=f"猫眼影片 ID 不匹配（期望 {expected_id}，实际 {movie_id}）",
                )
        except (TypeError, ValueError):
            pass

    showst = movie.get("showst")
    global_released = bool(movie.get("globalReleased"))
    on_sale = bool(movie.get("onSale"))
    pub_desc = str(movie.get("pubDesc") or "").strip()
    rt = str(movie.get("rt") or "").strip()
    ver = str(movie.get("ver") or movie.get("version") or "").strip()
    wish_raw = movie.get("wish")
    wish_count = int(wish_raw) if isinstance(wish_raw, (int, float)) else None

    if showst == 3 or global_released:
        status = STATUS_RELEASED
    elif showst in (2, 4) or on_sale:
        status = STATUS_PRESALE_OPEN
    elif ("中国大陆" in pub_desc) or bool(rt):
        status = STATUS_SCHEDULED
    else:
        status = STATUS_UNSCHEDULED

    detail_parts = [f"showst={showst}", f"onSale={on_sale}", f"globalReleased={global_released}"]
    if pub_desc:
        detail_parts.append(pub_desc)
    elif rt:
        detail_parts.append(f"上映日 {rt}")
    if ver:
        detail_parts.append(f"制式 {ver}")

    return SourceResult(
        source=source_name,
        ok=True,
        status=status,
        detail=" | ".join(detail_parts),
        release_date=rt,
        pub_desc=pub_desc,
        wish_count=wish_count,
        raw_meta={
            "id": movie_id,
            "nm": movie.get("nm"),
            "showst": showst,
            "onSale": on_sale,
            "globalReleased": global_released,
            "ver": ver,
        },
    )


def fetch_maoyan(movie_cfg: dict[str, Any], timeout: int = 12) -> SourceResult:
    """Fetch Maoyan movie detail with automatic fallback from m.maoyan to asgard API."""
    maoyan_id = int(movie_cfg["maoyan_id"])
    city_id = int(movie_cfg.get("maoyan_city_id", 10))
    endpoints = [
        (
            "m.maoyan",
            f"https://m.maoyan.com/ajax/detailmovie?movieId={maoyan_id}",
            {"User-Agent": MOBILE_UA, "Referer": f"https://m.maoyan.com/asgard/movie/{maoyan_id}"},
        ),
        (
            "i.maoyan(asgard)",
            f"https://i.maoyan.com/asgard/asgardapi/mmdb/movie/v5/{maoyan_id}.json?ci={city_id}",
            {"User-Agent": DESKTOP_UA, "Referer": f"https://m.maoyan.com/asgard/movie/{maoyan_id}"},
        ),
    ]

    errors: list[str] = []
    for label, url, headers in endpoints:
        try:
            body = _http_get_text(url, headers=headers, timeout=timeout)
        except Exception as exc:
            errors.append(f"{label}: {exc}")
            continue
        parsed = parse_maoyan_payload(body, expected_id=maoyan_id, source_name="maoyan")
        if parsed.ok:
            parsed.raw_meta["endpoint"] = label
            return parsed
        errors.append(f"{label}: {parsed.error}")

    return SourceResult(
        source="maoyan",
        ok=False,
        error="；".join(errors),
    )


def _extract_mainland_date(pubdate_list: list[str], release_date: str) -> str:
    """Extract YYYY-MM-DD mainland release date from Douban pubdate or release_date."""
    if release_date:
        return release_date.strip()
    for item in pubdate_list:
        text = str(item)
        if "中国大陆" in text:
            match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
            if match:
                return match.group(1)
    return ""


def parse_douban_payload(payload_text: str, expected_id: str | None = None) -> SourceResult:
    """Parse Douban Rexxar mobile movie API response into SourceResult."""
    stripped = payload_text.lstrip()
    if not stripped or stripped.startswith("<"):
        return SourceResult(
            source="douban",
            ok=False,
            error="疑似触发豆瓣风控或返回非JSON内容",
        )
    try:
        data = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        return SourceResult(source="douban", ok=False, error=f"豆瓣 JSON 解析失败: {exc}")

    if not isinstance(data, dict) or not data.get("title"):
        msg = data.get("msg") if isinstance(data, dict) else "响应格式异常"
        return SourceResult(source="douban", ok=False, error=f"豆瓣接口异常: {msg or '缺少 title 字段'}")

    actual_id = str(data.get("id") or "")
    if expected_id and actual_id and actual_id != str(expected_id):
        return SourceResult(
            source="douban",
            ok=False,
            error=f"豆瓣条目 ID 不匹配（期望 {expected_id}，实际 {actual_id}）",
        )

    pubdate_raw = data.get("pubdate") or []
    pubdate_list = [str(x) for x in pubdate_raw] if isinstance(pubdate_raw, list) else []
    release_date_raw = str(data.get("release_date") or "").strip()
    is_released = bool(data.get("is_released"))
    lineticket_url = str(data.get("lineticket_url") or "").strip()
    pre_release_desc = str(data.get("pre_release_desc") or "").strip()
    ticket_price_info = str(data.get("ticket_price_info") or "").strip()
    ticket_promo_text = str(data.get("ticket_promo_text") or "").strip()

    combined_ticket_text = f"{pre_release_desc} {ticket_promo_text}".strip()
    if is_released:
        status = STATUS_RELEASED
    elif lineticket_url or ticket_price_info or ("预售" in combined_ticket_text):
        status = STATUS_PRESALE_OPEN
    elif any("中国大陆" in x for x in pubdate_list) or bool(release_date_raw):
        status = STATUS_SCHEDULED
    else:
        status = STATUS_UNSCHEDULED

    clean_release_date = _extract_mainland_date(pubdate_list, release_date_raw)
    pub_desc = " / ".join(pubdate_list) if pubdate_list else (clean_release_date or "")

    detail_parts = [f"is_released={is_released}"]
    if pub_desc:
        detail_parts.append(pub_desc)
    if lineticket_url:
        detail_parts.append("含购票入口(lineticket_url)")
    if ticket_price_info:
        detail_parts.append(f"票价信息={ticket_price_info}")
    if combined_ticket_text:
        detail_parts.append(combined_ticket_text)

    return SourceResult(
        source="douban",
        ok=True,
        status=status,
        detail=" | ".join(detail_parts),
        release_date=clean_release_date,
        pub_desc=pub_desc,
        raw_meta={
            "id": actual_id,
            "title": data.get("title"),
            "is_released": is_released,
            "lineticket_url": lineticket_url,
            "ticket_price_info": ticket_price_info,
        },
    )


def fetch_douban(movie_cfg: dict[str, Any], timeout: int = 12) -> SourceResult:
    """Fetch Douban Rexxar v2 movie metadata."""
    douban_id = str(movie_cfg["douban_id"]).strip()
    url = f"https://m.douban.com/rexxar/api/v2/movie/{douban_id}"
    headers = {
        "User-Agent": MOBILE_UA,
        "Referer": f"https://m.douban.com/movie/subject/{douban_id}/",
    }
    try:
        body = _http_get_text(url, headers=headers, timeout=timeout)
    except Exception as exc:
        return SourceResult(source="douban", ok=False, error=f"请求失败: {exc}")
    return parse_douban_payload(body, expected_id=douban_id)


def parse_news_rss_xml(xml_text: str, limit: int = 3) -> list[NewsItem]:
    """Parse Google News RSS XML, sort newest first, and format timestamps in UTC+8."""
    root = ET.fromstring(xml_text)
    parsed_items: list[tuple[float, NewsItem]] = []

    for item in root.findall("./channel/item"):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None else ""

        title = raw_title
        if " - " in raw_title:
            head, tail = raw_title.rsplit(" - ", 1)
            if not source_name:
                source_name = tail.strip()
            if tail.strip() == source_name:
                title = head.strip()

        ts = 0.0
        pub_fmt = pub_raw
        if pub_raw:
            try:
                dt = email.utils.parsedate_to_datetime(pub_raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                ts = dt.timestamp()
                pub_fmt = dt.astimezone(TZ_SHANGHAI).strftime("%m-%d %H:%M")
            except (TypeError, ValueError):
                pass

        if title:
            parsed_items.append(
                (ts, NewsItem(title=title, link=link, pub_date=pub_fmt, source=source_name))
            )

    parsed_items.sort(key=lambda pair: pair[0], reverse=True)
    return [pair[1] for pair in parsed_items[:limit]]


def fetch_news_rss(
    movie_cfg: dict[str, Any], limit: int = 3, timeout: int = 12
) -> tuple[SourceResult, list[NewsItem]]:
    """Fetch auxiliary news digest from Google News Chinese RSS."""
    query = str(movie_cfg.get("news_query") or f"{movie_cfg['name']} 预售").strip()
    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    )
    try:
        xml_text = _http_get_text(url, headers={"User-Agent": DESKTOP_UA}, timeout=timeout)
        items = parse_news_rss_xml(xml_text, limit=limit)
    except Exception as exc:
        return (
            SourceResult(
                source="news_rss",
                ok=False,
                error=f"资讯 RSS 获取/解析失败: {exc}",
            ),
            [],
        )

    return (
        SourceResult(
            source="news_rss",
            ok=True,
            detail=f"抓取到 {len(items)} 条最新相关资讯",
        ),
        items,
    )
