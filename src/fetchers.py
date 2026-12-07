"""Fetchers and pure response parsers for Maoyan, Douban, and Google News RSS."""

from __future__ import annotations

import email.utils
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import (
    STATUS_PRESALE_OPEN,
    STATUS_RELEASED,
    STATUS_SCHEDULED,
    STATUS_UNSCHEDULED,
    MidnightCinema,
    NewsItem,
    OnSaleCinema,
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


def _http_request_text(
    url: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 12,
) -> str:
    """Perform HTTP request and return decoded UTF-8 text."""
    req = urllib.request.Request(url, data=data, headers=headers or {"User-Agent": DESKTOP_UA})
    opener = _build_opener()
    with opener.open(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status >= 400:
            raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
        return resp.read().decode("utf-8", errors="replace")


def _http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 12) -> str:
    """Perform HTTP GET and return decoded UTF-8 text."""
    return _http_request_text(url, headers=headers, timeout=timeout)


def _http_post_form(
    url: str,
    form_data: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout: int = 12,
) -> str:
    """Perform HTTP POST with x-www-form-urlencoded body."""
    merged_headers = {"User-Agent": MOBILE_UA, **(headers or {})}
    merged_headers["Content-Type"] = "application/x-www-form-urlencoded"
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    return _http_request_text(url, data=encoded, headers=merged_headers, timeout=timeout)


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


FLAGSHIP_HALL_KEYWORDS = ("IMAX", "DOLBY CINEMA", "杜比影院", "CINITY", "LUXE")
FLAGSHIP_LANDMARK_KEYWORDS = (
    "大融城",
    "上海影城",
    "正大乐",
    "正大广场",
    "太阳宫",
    "长风大悦城",
    "环贸",
    "iapm",
    "富绅",
    "五角场万达",
    "合生汇",
    "港汇",
    "博荟",
    "万象城",
    "荟聚",
    "久光",
    "世纪汇",
)
MIDNIGHT_TIME_RE = re.compile(r"(?:次日\s*00:|(?:^|[|\s])00:|23:5)")
AFTER_MIDNIGHT_ONLY_RE = re.compile(r"(?:^|[|\s])00:")


def is_flagship_midnight_cinema(
    name: str,
    hall_types: list[str] | None = None,
    cinemas_cfg: list[dict[str, Any]] | None = None,
) -> bool:
    """Return True if cinema matches IMAX/Dolby Cinema/CINITY/LUXE or configured flagship malls."""
    combined_upper = " ".join([name, *(hall_types or [])]).upper()
    if any(kw in combined_upper for kw in FLAGSHIP_HALL_KEYWORDS):
        return True

    lower_name = name.lower()
    if any(kw.lower() in lower_name for kw in FLAGSHIP_LANDMARK_KEYWORDS):
        return True

    for item in cinemas_cfg or []:
        cfg_name = str(item.get("name") or "")
        # Extract branch token inside parentheses if present (e.g. 静安大融城店 -> 静安大融城)
        branch = re.sub(r"[（）()]", " ", cfg_name)
        for token in branch.split():
            clean = token.replace("店", "").strip()
            if len(clean) >= 3 and clean in name:
                return True
    return False


def _parse_maoyan_ajax_movie_json(payload_text: str) -> tuple[list[dict[str, Any]], bool, int, str]:
    """Validate and unpack Maoyan /ajax/movie JSON into (raw_cinemas, has_more, total, err)."""
    stripped = payload_text.lstrip()
    if not stripped or stripped.startswith("<"):
        return [], False, 0, "疑似触发猫眼排片风控/返回非JSON内容"
    try:
        data = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        return [], False, 0, f"猫眼排片 JSON 解析失败: {exc}"

    if not isinstance(data, dict) or "cinemas" not in data:
        return [], False, 0, "猫眼排片响应缺少 cinemas 字段"

    raw_cinemas = data.get("cinemas") or []
    if not isinstance(raw_cinemas, list):
        return [], False, 0, "猫眼排片 cinemas 字段格式异常"

    paging = data.get("paging") or {}
    has_more = bool(paging.get("hasMore"))
    try:
        total = int(paging.get("total") or len(raw_cinemas))
    except (TypeError, ValueError):
        total = len(raw_cinemas)
    return raw_cinemas, has_more, total, ""


def _extract_cinema_row(
    row: dict[str, Any], cinemas_cfg: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    """Extract normalized cinema fields from a Maoyan /ajax/movie cinema row."""
    if not isinstance(row, dict):
        return None
    try:
        cinema_id = int(row.get("id"))
    except (TypeError, ValueError):
        return None

    name = str(row.get("nm") or "").strip()
    if not name:
        return None

    tag = row.get("tag") if isinstance(row.get("tag"), dict) else {}
    hall_types: list[str] = []
    vo_list = tag.get("hallTypeVOList")
    if isinstance(vo_list, list) and vo_list:
        hall_types = [
            str(vo.get("name")).strip()
            for vo in vo_list
            if isinstance(vo, dict) and vo.get("name")
        ]
    elif isinstance(tag.get("hallType"), list):
        hall_types = [str(x).strip() for x in tag["hallType"] if x]

    return {
        "cinema_id": cinema_id,
        "name": name,
        "price": str(row.get("sellPrice") or "").strip(),
        "address": str(row.get("addr") or "").strip(),
        "show_times": str(row.get("showTimes") or "").strip(),
        "hall_types": hall_types,
        "is_flagship": is_flagship_midnight_cinema(name, hall_types, cinemas_cfg=cinemas_cfg),
    }


def parse_maoyan_midnight_cinemas(
    payload_text: str,
    play_date: str,
    only_after_midnight: bool = False,
    cinemas_cfg: list[dict[str, Any]] | None = None,
) -> tuple[list[MidnightCinema], bool, str]:
    """Parse Maoyan /ajax/movie cinema list payload for midnight screening candidates."""
    raw_cinemas, has_more, _, err = _parse_maoyan_ajax_movie_json(payload_text)
    if err:
        return [], False, err

    results: list[MidnightCinema] = []
    for row in raw_cinemas:
        parsed = _extract_cinema_row(row, cinemas_cfg=cinemas_cfg)
        if parsed is None:
            continue
        show_times = parsed["show_times"]
        if only_after_midnight:
            if not show_times or not AFTER_MIDNIGHT_ONLY_RE.search(show_times):
                continue
        else:
            if show_times and not MIDNIGHT_TIME_RE.search(show_times):
                continue

        results.append(
            MidnightCinema(
                cinema_id=parsed["cinema_id"],
                name=parsed["name"],
                price=parsed["price"],
                address=parsed["address"],
                show_times=show_times or "已放零点场排片",
                hall_types=parsed["hall_types"],
                play_date=play_date,
                is_flagship=parsed["is_flagship"],
            )
        )

    return results, has_more, ""


def parse_maoyan_onsale_cinemas(
    raw_cinemas: list[dict[str, Any]],
    play_date: str,
    cinemas_cfg: list[dict[str, Any]] | None = None,
) -> list[OnSaleCinema]:
    """Convert raw Maoyan /ajax/movie cinema rows into OnSaleCinema objects."""
    results: list[OnSaleCinema] = []
    for row in raw_cinemas:
        parsed = _extract_cinema_row(row, cinemas_cfg=cinemas_cfg)
        if parsed is None:
            continue
        results.append(
            OnSaleCinema(
                cinema_id=parsed["cinema_id"],
                name=parsed["name"],
                price=parsed["price"],
                address=parsed["address"],
                show_times=parsed["show_times"] or "已开放选座",
                hall_types=parsed["hall_types"],
                play_date=play_date,
                is_flagship=parsed["is_flagship"],
            )
        )
    return results


def _resolve_midnight_date(movie_cfg: dict[str, Any], release_date: str) -> str:
    """Resolve pre-release evening date (midnight_date config or release_date - 1 day)."""
    configured = str(movie_cfg.get("midnight_date") or "").strip()
    if configured:
        return configured[:10]
    if release_date:
        try:
            rel_day = date.fromisoformat(release_date[:10])
            return (rel_day - timedelta(days=1)).isoformat()
        except ValueError:
            pass
    return ""


def _price_sort_key(price_str: str) -> float:
    try:
        return float(price_str)
    except (TypeError, ValueError):
        return 9999.0


DEFAULT_CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "maoyan_cache.json"
CACHE_TTL_SECONDS = 300


def _read_day_cache(
    cache_path: Path | None, maoyan_id: int, city_id: int, day: str, min_pages: int
) -> tuple[list[dict[str, Any]], int] | None:
    """Return fresh cached (raw_cinemas, paging_total) if within TTL and sufficient pages."""
    if cache_path is None or not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        key = f"{maoyan_id}:{city_id}:{day}"
        entry = data.get(key)
        if not isinstance(entry, dict):
            return None
        if time.time() - float(entry.get("ts") or 0) > CACHE_TTL_SECONDS:
            return None
        cached_pages = int(entry.get("pages") or 0)
        is_complete = bool(entry.get("complete"))
        if not is_complete and cached_pages < min_pages:
            return None
        rows = entry.get("rows")
        total = int(entry.get("total") or 0)
        if isinstance(rows, list):
            return rows, total
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return None


def _write_day_cache(
    cache_path: Path | None,
    maoyan_id: int,
    city_id: int,
    day: str,
    pages: int,
    complete: bool,
    rows: list[dict[str, Any]],
    total: int,
) -> None:
    """Persist fresh Maoyan /ajax/movie snapshot atomically to avoid burst rate-limits."""
    if cache_path is None:
        return
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, Any] = {}
        if cache_path.is_file():
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        now = time.time()
        cleaned = {
            k: v
            for k, v in existing.items()
            if isinstance(v, dict) and now - float(v.get("ts") or 0) <= CACHE_TTL_SECONDS
        }
        cleaned[f"{maoyan_id}:{city_id}:{day}"] = {
            "ts": now,
            "pages": pages,
            "complete": complete,
            "total": total,
            "rows": rows,
        }
        tmp = cache_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cleaned, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cache_path)
    except (OSError, TypeError, json.JSONDecodeError):
        pass


def _query_maoyan_day_raw(
    maoyan_id: int,
    city_id: int,
    day: str,
    max_pages: int = 5,
    timeout: int = 12,
    page_delay: float = 0.35,
    cache_path: Path | None = DEFAULT_CACHE_PATH,
) -> tuple[list[dict[str, Any]], int]:
    """Paginate Maoyan /ajax/movie with pacing and short-TTL cache."""
    cached = _read_day_cache(cache_path, maoyan_id, city_id, day, max_pages)
    if cached is not None:
        return cached

    headers = {"Referer": f"https://m.maoyan.com/asgard/movie/{maoyan_id}"}
    collected: list[dict[str, Any]] = []
    offset = 0
    paging_total = 0
    pages_fetched = 0
    complete = False

    for page_idx in range(max_pages):
        if page_idx > 0 and page_delay > 0:
            time.sleep(page_delay)
        ts_ms = round(time.time() * 1000)
        url = f"https://m.maoyan.com/ajax/movie?forceUpdate={ts_ms}"
        form = {
            "movieId": maoyan_id,
            "day": day,
            "offset": offset,
            "limit": 20,
            "districtId": -1,
            "lineId": -1,
            "hallType": -1,
            "brandId": -1,
            "serviceId": -1,
            "areaId": -1,
            "stationId": -1,
            "item": "",
            "updateShowDay": "false",
            "reqId": ts_ms,
            "cityId": city_id,
        }
        body = _http_post_form(url, form, headers=headers, timeout=timeout)
        raw_cinemas, has_more, total, err = _parse_maoyan_ajax_movie_json(body)
        if err:
            raise RuntimeError(err)
        pages_fetched += 1
        paging_total = max(paging_total, total)
        collected.extend(raw_cinemas)
        if not has_more or not raw_cinemas:
            complete = True
            break
        offset += len(raw_cinemas)

    _write_day_cache(
        cache_path, maoyan_id, city_id, day, pages_fetched, complete, collected, paging_total
    )
    return collected, paging_total


def fetch_maoyan_midnight(
    movie_cfg: dict[str, Any],
    release_date: str = "",
    cinemas_cfg: list[dict[str, Any]] | None = None,
    max_pages: int = 5,
    timeout: int = 12,
    cache_path: Path | None = DEFAULT_CACHE_PATH,
    include_release_day: bool = False,
) -> tuple[SourceResult, list[MidnightCinema], str]:
    """Fetch Shanghai cinemas currently selling midnight screenings on Maoyan."""
    midnight_date = _resolve_midnight_date(movie_cfg, release_date)
    if not midnight_date:
        return (
            SourceResult(
                source="maoyan_midnight",
                ok=True,
                detail="尚未定档，暂不查询零点场",
            ),
            [],
            "",
        )

    maoyan_id = int(movie_cfg["maoyan_id"])
    city_id = int(movie_cfg.get("maoyan_city_id", 10))

    def filter_midnight_rows(
        raw_rows: list[dict[str, Any]], play_date: str, only_after_midnight: bool
    ) -> list[MidnightCinema]:
        payload = json.dumps({"cinemas": raw_rows, "paging": {"hasMore": False}})
        items, _, _ = parse_maoyan_midnight_cinemas(
            payload,
            play_date=play_date,
            only_after_midnight=only_after_midnight,
            cinemas_cfg=cinemas_cfg,
        )
        return items

    try:
        raw_pre, _ = _query_maoyan_day_raw(
            maoyan_id,
            city_id,
            midnight_date,
            max_pages=max_pages,
            timeout=timeout,
            cache_path=cache_path,
        )
        candidates = filter_midnight_rows(raw_pre, midnight_date, only_after_midnight=False)
        rel_day = release_date[:10] if release_date else ""
        if include_release_day and rel_day and rel_day != midnight_date:
            # Optional second-day probe for post-midnight 00:xx shows on release_date
            raw_rel, _ = _query_maoyan_day_raw(
                maoyan_id,
                city_id,
                rel_day,
                max_pages=1,
                timeout=timeout,
                cache_path=cache_path,
            )
            candidates.extend(filter_midnight_rows(raw_rel, rel_day, only_after_midnight=True))
    except Exception as exc:
        return (
            SourceResult(
                source="maoyan_midnight",
                ok=False,
                error=f"零点场查询失败: {exc}",
            ),
            [],
            midnight_date,
        )

    deduped: dict[int, MidnightCinema] = {}
    for item in candidates:
        if item.cinema_id not in deduped:
            deduped[item.cinema_id] = item

    ordered = sorted(
        deduped.values(),
        key=lambda c: (not c.is_flagship, _price_sort_key(c.price), c.name),
    )
    city_name = movie_cfg.get("city_name", "上海")
    return (
        SourceResult(
            source="maoyan_midnight",
            ok=True,
            detail=f"{midnight_date} {city_name}零点场已开售 {len(ordered)} 家",
        ),
        ordered,
        midnight_date,
    )


def fetch_maoyan_day_cinemas(
    movie_cfg: dict[str, Any],
    day: str,
    cinemas_cfg: list[dict[str, Any]] | None = None,
    max_pages: int = 2,
    timeout: int = 12,
    cache_path: Path | None = DEFAULT_CACHE_PATH,
) -> tuple[SourceResult, int, list[OnSaleCinema]]:
    """Fetch Shanghai on-sale cinemas for a specific date from Maoyan."""
    if not day:
        return (
            SourceResult(source="maoyan_day", ok=True, detail="未指定日期"),
            0,
            [],
        )

    maoyan_id = int(movie_cfg["maoyan_id"])
    city_id = int(movie_cfg.get("maoyan_city_id", 10))
    try:
        raw_rows, paging_total = _query_maoyan_day_raw(
            maoyan_id,
            city_id,
            day[:10],
            max_pages=max_pages,
            timeout=timeout,
            cache_path=cache_path,
        )
    except Exception as exc:
        return (
            SourceResult(source="maoyan_day", ok=False, error=f"{day[:10]} 排片查询失败: {exc}"),
            0,
            [],
        )

    parsed = parse_maoyan_onsale_cinemas(raw_rows, play_date=day[:10], cinemas_cfg=cinemas_cfg)
    deduped: dict[int, OnSaleCinema] = {}
    for item in parsed:
        if item.cinema_id not in deduped:
            deduped[item.cinema_id] = item

    ordered = sorted(
        deduped.values(),
        key=lambda c: (not c.is_flagship, _price_sort_key(c.price), c.name),
    )
    total_count = max(paging_total, len(ordered))
    city_name = movie_cfg.get("city_name", "上海")
    return (
        SourceResult(
            source="maoyan_day",
            ok=True,
            detail=f"{day[:10]} {city_name}已有 {total_count} 家影院开售",
        ),
        total_count,
        ordered,
    )


def parse_maoyan_cinema_search(
    payload_text: str,
    cinemas_cfg: list[dict[str, Any]] | None = None,
) -> tuple[list[OnSaleCinema], str]:
    """Parse Maoyan Apollo cinema search JSON (stype=2) into OnSaleCinema list."""
    stripped = payload_text.lstrip()
    if not stripped or stripped.startswith("<"):
        return [], "疑似触发猫眼搜索风控/返回非JSON内容"
    try:
        data = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        return [], f"猫眼影院搜索 JSON 解析失败: {exc}"

    if not isinstance(data, dict) or not data.get("success", True):
        return [], "猫眼影院搜索接口返回失败"

    raw_list = (data.get("cinemas") or {}).get("list") or []
    if not isinstance(raw_list, list):
        return [], ""

    results: list[OnSaleCinema] = []
    for row in raw_list:
        parsed = _extract_cinema_row(row, cinemas_cfg=cinemas_cfg)
        if parsed is None:
            continue
        results.append(
            OnSaleCinema(
                cinema_id=parsed["cinema_id"],
                name=parsed["name"],
                price=parsed["price"],
                address=parsed["address"],
                show_times="点击直达影院查看实时场次",
                hall_types=parsed["hall_types"],
                play_date="",
                is_flagship=parsed["is_flagship"],
            )
        )
    return results, ""


def fetch_maoyan_cinema_search(
    movie_cfg: dict[str, Any],
    keyword: str,
    cinemas_cfg: list[dict[str, Any]] | None = None,
    timeout: int = 12,
) -> tuple[SourceResult, list[OnSaleCinema]]:
    """Query Maoyan lightweight Apollo cinema search endpoint (1 single GET, no burst)."""
    clean_kw = str(keyword or "").strip()
    if not clean_kw:
        return SourceResult(source="maoyan_search", ok=True, detail="空关键词"), []

    city_id = int(movie_cfg.get("maoyan_city_id", 10))
    url = (
        f"https://i.maoyan.com/apollo/ajax/search?kw={urllib.parse.quote(clean_kw)}"
        f"&cityId={city_id}&stype=2"
    )
    try:
        body = _http_get_text(
            url,
            headers={"User-Agent": MOBILE_UA, "Referer": "https://m.maoyan.com/"},
            timeout=timeout,
        )
    except Exception as exc:
        return SourceResult(source="maoyan_search", ok=False, error=f"影院搜索失败: {exc}"), []

    items, err = parse_maoyan_cinema_search(body, cinemas_cfg=cinemas_cfg)
    if err:
        return SourceResult(source="maoyan_search", ok=False, error=err), []

    ordered = sorted(
        items,
        key=lambda c: (not c.is_flagship, _price_sort_key(c.price), c.name),
    )
    return (
        SourceResult(
            source="maoyan_search",
            ok=True,
            detail=f"猫眼匹配「{clean_kw}」{len(ordered)} 家影院",
        ),
        ordered,
    )
