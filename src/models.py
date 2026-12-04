"""Core data models and status definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STATUS_UNKNOWN = "unknown"
STATUS_UNSCHEDULED = "unscheduled"
STATUS_SCHEDULED = "scheduled"
STATUS_PRESALE_OPEN = "presale_open"
STATUS_RELEASED = "released"

STATUS_RANK: dict[str, int] = {
    STATUS_UNKNOWN: -1,
    STATUS_UNSCHEDULED: 0,
    STATUS_SCHEDULED: 1,
    STATUS_PRESALE_OPEN: 2,
    STATUS_RELEASED: 3,
}

STATUS_META: dict[str, dict[str, str]] = {
    STATUS_UNKNOWN: {"label": "状态未知（数据源异常）", "emoji": "⚠️"},
    STATUS_UNSCHEDULED: {"label": "尚未定档 · 未开预售", "emoji": "⏳"},
    STATUS_SCHEDULED: {"label": "已定档 · 暂未开启预售", "emoji": "🗓️"},
    STATUS_PRESALE_OPEN: {"label": "已开启正式预售！可立即购票", "emoji": "🚨"},
    STATUS_RELEASED: {"label": "已正式上映！购票通道开放中", "emoji": "🎬"},
}


@dataclass
class NewsItem:
    """Normalized news headline from RSS digest."""

    title: str
    link: str
    pub_date: str
    source: str = ""


@dataclass
class MidnightCinema:
    """Shanghai cinema currently selling midnight premiere screenings."""

    cinema_id: int
    name: str
    price: str
    address: str
    show_times: str
    hall_types: list[str] = field(default_factory=list)
    play_date: str = ""
    is_flagship: bool = False


@dataclass
class OnSaleCinema:
    """Shanghai cinema currently selling tickets on a target show date."""

    cinema_id: int
    name: str
    price: str
    address: str
    show_times: str
    hall_types: list[str] = field(default_factory=list)
    play_date: str = ""
    is_flagship: bool = False


@dataclass
class SourceResult:
    """Result returned by a single data source fetcher."""

    source: str
    ok: bool
    status: str = STATUS_UNKNOWN
    detail: str = ""
    error: str = ""
    release_date: str = ""
    pub_desc: str = ""
    wish_count: int | None = None
    raw_meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class DetectionReport:
    """Aggregated presale detection output across all monitored sources."""

    overall_status: str
    has_core_error: bool
    checked_at: str
    maoyan: SourceResult
    douban: SourceResult
    news: SourceResult
    news_items: list[NewsItem] = field(default_factory=list)
    news_hint: str = ""
    release_date: str = ""
    pub_desc: str = ""
    wish_count: int | None = None
    errors: list[str] = field(default_factory=list)
    midnight: SourceResult | None = None
    midnight_date: str = ""
    midnight_cinemas: list[MidnightCinema] = field(default_factory=list)
    new_midnight_cinemas: list[MidnightCinema] = field(default_factory=list)
