"""Status aggregation, false-positive guard, state persistence, and routing logic."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import (
    STATUS_PRESALE_OPEN,
    STATUS_RANK,
    STATUS_RELEASED,
    STATUS_UNKNOWN,
    DetectionReport,
    NewsItem,
    SourceResult,
)

TZ_SHANGHAI = timezone(timedelta(hours=8))

MAINLAND_CUE_RE = re.compile(r"(中国大陆|内地|国内|全国)")
PRESALE_OPEN_RE = re.compile(r"(正式开启预售|全面开启预售|开启预售|预售开启|正式预售)")
EXCLUSION_CUE_RE = re.compile(r"(北美|韩国|海外|早鸟|传闻|网传|预计|有望|曝|或于)")


def evaluate_news_hint(news_items: list[NewsItem]) -> str:
    """Return an informational hint if a headline indicates mainland presale without false positives."""
    for item in news_items:
        text = item.title
        if (
            MAINLAND_CUE_RE.search(text)
            and PRESALE_OPEN_RE.search(text)
            and not EXCLUSION_CUE_RE.search(text)
        ):
            return text
    return ""


def aggregate_report(
    maoyan_res: SourceResult,
    douban_res: SourceResult,
    news_res: SourceResult,
    news_items: list[NewsItem],
    checked_at: str | None = None,
) -> DetectionReport:
    """Aggregate core sources and auxiliary news into a DetectionReport."""
    now_str = checked_at or datetime.now(TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")
    errors: list[str] = []

    if not maoyan_res.ok:
        errors.append(f"猫眼数据源异常：{maoyan_res.error}")
    if not douban_res.ok:
        errors.append(f"豆瓣数据源异常：{douban_res.error}")
    if not news_res.ok:
        errors.append(f"资讯 RSS 异常（不影响主判定）：{news_res.error}")

    # Maoyan is the primary authority for domestic presale status. If it fails
    # (or both core sources fail), flag has_core_error so we never falsely say "未开预售".
    has_core_error = not maoyan_res.ok

    valid_core_statuses = [
        res.status
        for res in (maoyan_res, douban_res)
        if res.ok and res.status in STATUS_RANK and res.status != STATUS_UNKNOWN
    ]
    if valid_core_statuses:
        overall_status = max(valid_core_statuses, key=lambda st: STATUS_RANK[st])
    else:
        overall_status = STATUS_UNKNOWN

    release_date = maoyan_res.release_date or douban_res.release_date or ""
    pub_desc = maoyan_res.pub_desc or douban_res.pub_desc or ""
    wish_count = maoyan_res.wish_count
    news_hint = evaluate_news_hint(news_items)

    return DetectionReport(
        overall_status=overall_status,
        has_core_error=has_core_error,
        checked_at=now_str,
        maoyan=maoyan_res,
        douban=douban_res,
        news=news_res,
        news_items=news_items,
        news_hint=news_hint,
        release_date=release_date,
        pub_desc=pub_desc,
        wish_count=wish_count,
        errors=errors,
    )


def decide_notification(
    report: DetectionReport,
    prev_state: dict[str, Any],
    force_full: bool = False,
) -> tuple[str, bool]:
    """Decide notification template mode and whether to @all."""
    status = report.overall_status
    last_status = str(prev_state.get("last_status") or "")
    last_alerted = str(prev_state.get("last_alerted_status") or "")

    if force_full:
        return "full_guide", status in (STATUS_PRESALE_OPEN, STATUS_RELEASED)

    if status in (STATUS_PRESALE_OPEN, STATUS_RELEASED) and last_alerted != status:
        return "alert_full", True

    if (
        last_status in STATUS_RANK
        and last_status != STATUS_UNKNOWN
        and status in STATUS_RANK
        and STATUS_RANK[status] > STATUS_RANK[last_status]
    ):
        return "alert_full", True

    if report.has_core_error:
        return "error_alert", False

    return "daily_brief", False


class StateStore:
    """Atomic JSON persistence for deduping status alerts and tracking wish deltas."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, Any]:
        """Load previous state or return empty dict if missing/corrupt."""
        if not self.path.is_file():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save(self, report: DetectionReport, mode: str, prev_state: dict[str, Any]) -> dict[str, Any]:
        """Persist updated detection state atomically."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        last_alerted = prev_state.get("last_alerted_status", "")
        if mode == "alert_full":
            last_alerted = report.overall_status

        # Preserve last known valid status when a transient core error happens
        persisted_status = (
            report.overall_status
            if report.overall_status != STATUS_UNKNOWN
            else prev_state.get("last_status", STATUS_UNKNOWN)
        )
        persisted_wish = (
            report.wish_count if report.wish_count is not None else prev_state.get("last_wish")
        )

        new_state = {
            "last_status": persisted_status,
            "last_alerted_status": last_alerted,
            "last_checked_at": report.checked_at,
            "last_wish": persisted_wish,
            "last_pub_desc": report.pub_desc or prev_state.get("last_pub_desc", ""),
            "last_mode": mode,
        }

        tmp_path = self.path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(new_state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(self.path)
        return new_state

    def reset(self) -> bool:
        """Delete stored state file if present."""
        if self.path.is_file():
            self.path.unlink()
            return True
        return False
