"""Unit tests for parsers, false-positive guard, state routing, signing, and formatting."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import tempfile
import unittest
import urllib.parse
from pathlib import Path

from src.config import load_cinemas_config, load_movie_config
from src.detector import StateStore, aggregate_report, decide_notification, evaluate_news_hint
from src.dingtalk import build_signed_webhook_url
from src.fetchers import parse_douban_payload, parse_maoyan_payload, parse_news_rss_xml
from src.formatter import _build_v2_radar_url, format_dingtalk_markdown
from src.models import (
    STATUS_PRESALE_OPEN,
    STATUS_RELEASED,
    STATUS_SCHEDULED,
    STATUS_UNKNOWN,
    STATUS_UNSCHEDULED,
    NewsItem,
    SourceResult,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class MaoyanParserTests(unittest.TestCase):
    def test_scheduled_showst_1(self) -> None:
        payload = json.dumps(
            {
                "detailMovie": {
                    "id": 1474442,
                    "nm": "复仇者联盟5",
                    "showst": 1,
                    "globalReleased": False,
                    "onSale": False,
                    "pubDesc": "2026-12-16中国大陆上映",
                    "rt": "2026-12-16",
                    "wish": 1308005,
                }
            }
        )
        res = parse_maoyan_payload(payload, expected_id=1474442)
        self.assertTrue(res.ok)
        self.assertEqual(res.status, STATUS_SCHEDULED)
        self.assertEqual(res.release_date, "2026-12-16")
        self.assertEqual(res.wish_count, 1308005)

    def test_presale_open_showst_4(self) -> None:
        payload = json.dumps(
            {
                "data": {
                    "movie": {
                        "id": 1474442,
                        "nm": "复仇者联盟5",
                        "showst": 4,
                        "globalReleased": False,
                        "onSale": False,
                        "pubDesc": "2026-12-16中国大陆上映",
                        "rt": "2026-12-16",
                    }
                }
            }
        )
        res = parse_maoyan_payload(payload, expected_id=1474442)
        self.assertTrue(res.ok)
        self.assertEqual(res.status, STATUS_PRESALE_OPEN)

    def test_presale_open_on_sale_true(self) -> None:
        payload = json.dumps(
            {
                "detailMovie": {
                    "id": 1474442,
                    "nm": "复仇者联盟5",
                    "showst": 1,
                    "globalReleased": False,
                    "onSale": True,
                    "pubDesc": "2026-12-16中国大陆上映",
                    "rt": "2026-12-16",
                }
            }
        )
        res = parse_maoyan_payload(payload, expected_id=1474442)
        self.assertTrue(res.ok)
        self.assertEqual(res.status, STATUS_PRESALE_OPEN)

    def test_released_showst_3(self) -> None:
        payload = json.dumps(
            {
                "detailMovie": {
                    "id": 1474442,
                    "nm": "复仇者联盟5",
                    "showst": 3,
                    "globalReleased": True,
                    "onSale": True,
                    "pubDesc": "2026-12-16中国大陆上映",
                    "rt": "2026-12-16",
                }
            }
        )
        res = parse_maoyan_payload(payload, expected_id=1474442)
        self.assertTrue(res.ok)
        self.assertEqual(res.status, STATUS_RELEASED)

    def test_html_wind_control_error(self) -> None:
        res = parse_maoyan_payload("<html><body>验证中心</body></html>", expected_id=1474442)
        self.assertFalse(res.ok)
        self.assertIn("风控", res.error)

    def test_invalid_json_error(self) -> None:
        res = parse_maoyan_payload("{bad json", expected_id=1474442)
        self.assertFalse(res.ok)
        self.assertIn("JSON", res.error)


class DoubanParserTests(unittest.TestCase):
    def test_scheduled(self) -> None:
        payload = json.dumps(
            {
                "id": "36011202",
                "title": "复仇者联盟5",
                "pubdate": ["2026-12-16(中国大陆)"],
                "release_date": "2026-12-16",
                "is_released": False,
                "lineticket_url": "",
                "pre_release_desc": "",
                "ticket_price_info": "",
                "ticket_promo_text": "",
            }
        )
        res = parse_douban_payload(payload, expected_id="36011202")
        self.assertTrue(res.ok)
        self.assertEqual(res.status, STATUS_SCHEDULED)
        self.assertEqual(res.release_date, "2026-12-16")

    def test_presale_open_via_lineticket(self) -> None:
        payload = json.dumps(
            {
                "id": "36011202",
                "title": "复仇者联盟5",
                "pubdate": ["2026-12-16(中国大陆)"],
                "release_date": "2026-12-16",
                "is_released": False,
                "lineticket_url": "douban://douban.com/movie/36011202/ticket",
                "pre_release_desc": "",
                "ticket_price_info": "",
                "ticket_promo_text": "",
            }
        )
        res = parse_douban_payload(payload, expected_id="36011202")
        self.assertTrue(res.ok)
        self.assertEqual(res.status, STATUS_PRESALE_OPEN)

    def test_released(self) -> None:
        payload = json.dumps(
            {
                "id": "36011202",
                "title": "复仇者联盟5",
                "pubdate": ["2026-12-16(中国大陆)"],
                "is_released": True,
                "lineticket_url": "douban://douban.com/movie/36011202/ticket",
            }
        )
        res = parse_douban_payload(payload, expected_id="36011202")
        self.assertTrue(res.ok)
        self.assertEqual(res.status, STATUS_RELEASED)


class NewsAndGuardTests(unittest.TestCase):
    def test_rss_sort_and_source_cleanup(self) -> None:
        xml_sample = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>较早的新闻 - 驱动之家</title>
            <link>https://example.com/1</link>
            <pubDate>Sun, 29 Nov 2026 00:57:33 GMT</pubDate>
            <source>驱动之家</source>
          </item>
          <item>
            <title>最新的新闻 - 澎湃新闻</title>
            <link>https://example.com/2</link>
            <pubDate>Thu, 03 Dec 2026 23:24:00 GMT</pubDate>
            <source>澎湃新闻</source>
          </item>
        </channel></rss>
        """
        items = parse_news_rss_xml(xml_sample, limit=3)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].title, "最新的新闻")
        self.assertEqual(items[0].source, "澎湃新闻")
        self.assertEqual(items[0].pub_date, "12-04 07:24")

    def test_false_positive_protection(self) -> None:
        false_items = [
            NewsItem(
                title="《复仇者联盟5》预售破亿 超两部DC片各自北美总票房",
                link="https://example.com/na",
                pub_date="11-26 16:43",
            ),
            NewsItem(
                title="《复联5》抢票大战提前上演，儒意电影推出早鸟票：售价59元起，多地已售罄",
                link="https://example.com/early",
                pub_date="11-29 08:57",
            ),
            NewsItem(
                title="网传《复仇者联盟5》国内下周开启预售",
                link="https://example.com/rumor",
                pub_date="12-01 10:00",
            ),
        ]
        self.assertEqual(evaluate_news_hint(false_items), "")

        # Even if news matches mainland formal presale, core status remains scheduled
        true_hint_items = [
            NewsItem(
                title="《复仇者联盟5》中国大陆正式开启预售，全国IMAX同步开抢",
                link="https://example.com/cn",
                pub_date="12-08 10:00",
            )
        ]
        report = aggregate_report(
            maoyan_res=SourceResult(source="maoyan", ok=True, status=STATUS_SCHEDULED),
            douban_res=SourceResult(source="douban", ok=True, status=STATUS_SCHEDULED),
            news_res=SourceResult(source="news_rss", ok=True),
            news_items=true_hint_items,
            checked_at="2026-12-08 10:00:00",
        )
        self.assertEqual(report.overall_status, STATUS_SCHEDULED)
        self.assertIn("正式开启预售", report.news_hint)


class DetectorAndStateTests(unittest.TestCase):
    def test_presale_transition_alert_and_dedup(self) -> None:
        maoyan_presale = SourceResult(source="maoyan", ok=True, status=STATUS_PRESALE_OPEN)
        douban_sched = SourceResult(source="douban", ok=True, status=STATUS_SCHEDULED)
        news_ok = SourceResult(source="news_rss", ok=True)

        report = aggregate_report(
            maoyan_presale, douban_sched, news_ok, [], checked_at="2026-12-08 10:00:00"
        )
        self.assertEqual(report.overall_status, STATUS_PRESALE_OPEN)
        self.assertFalse(report.has_core_error)

        mode1, at_all1 = decide_notification(report, {"last_status": STATUS_SCHEDULED})
        self.assertEqual((mode1, at_all1), ("alert_full", True))

        # Second check on next day should not re-trigger @all alert
        mode2, at_all2 = decide_notification(
            report,
            {"last_status": STATUS_PRESALE_OPEN, "last_alerted_status": STATUS_PRESALE_OPEN},
        )
        self.assertEqual((mode2, at_all2), ("daily_brief", False))

    def test_unscheduled_to_scheduled_alerts_once(self) -> None:
        report = aggregate_report(
            maoyan_res=SourceResult(source="maoyan", ok=True, status=STATUS_SCHEDULED),
            douban_res=SourceResult(source="douban", ok=True, status=STATUS_UNSCHEDULED),
            news_res=SourceResult(source="news_rss", ok=True),
            news_items=[],
            checked_at="2026-12-04 10:00:00",
        )
        mode, at_all = decide_notification(report, {"last_status": STATUS_UNSCHEDULED})
        self.assertEqual((mode, at_all), ("alert_full", True))

    def test_maoyan_error_forces_error_alert_even_if_douban_ok(self) -> None:
        report = aggregate_report(
            maoyan_res=SourceResult(source="maoyan", ok=False, error="风控拦截"),
            douban_res=SourceResult(source="douban", ok=True, status=STATUS_SCHEDULED),
            news_res=SourceResult(source="news_rss", ok=True),
            news_items=[],
            checked_at="2026-12-04 10:00:00",
        )
        self.assertTrue(report.has_core_error)
        mode, at_all = decide_notification(report, {"last_status": STATUS_SCHEDULED})
        self.assertEqual((mode, at_all), ("error_alert", False))

    def test_state_store_roundtrip_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = StateStore(Path(tmpdir) / "state.json")
            self.assertEqual(store.load(), {})
            report = aggregate_report(
                maoyan_res=SourceResult(
                    source="maoyan",
                    ok=True,
                    status=STATUS_SCHEDULED,
                    pub_desc="2026-12-16中国大陆上映",
                    wish_count=1308005,
                ),
                douban_res=SourceResult(source="douban", ok=True, status=STATUS_SCHEDULED),
                news_res=SourceResult(source="news_rss", ok=True),
                news_items=[],
                checked_at="2026-12-04 10:00:00",
            )
            saved = store.save(report, mode="daily_brief", prev_state={})
            self.assertEqual(saved["last_status"], STATUS_SCHEDULED)
            self.assertEqual(saved["last_wish"], 1308005)
            self.assertEqual(store.load()["last_status"], STATUS_SCHEDULED)
            self.assertTrue(store.reset())
            self.assertFalse(store.reset())


class DingTalkAndFormatterTests(unittest.TestCase):
    def test_hmac_signing_spec(self) -> None:
        ts = 1700000000000
        secret = "SECtestsecret123"
        webhook = "https://oapi.dingtalk.com/robot/send?access_token=abc"
        signed = build_signed_webhook_url(webhook, secret=secret, timestamp_ms=ts)

        string_to_sign = f"{ts}\n{secret}".encode("utf-8")
        expected_sig = urllib.parse.quote_plus(
            base64.b64encode(hmac.new(secret.encode("utf-8"), string_to_sign, hashlib.sha256).digest())
        )
        self.assertEqual(signed, f"{webhook}&timestamp={ts}&sign={expected_sig}")

    def test_formatter_all_modes(self) -> None:
        movie_cfg = load_movie_config(PROJECT_ROOT / "config" / "movie.toml")
        cinemas = load_cinemas_config(PROJECT_ROOT / "config" / "cinemas.toml")
        self.assertEqual(len(cinemas), 7)

        report_ok = aggregate_report(
            maoyan_res=SourceResult(
                source="maoyan",
                ok=True,
                status=STATUS_PRESALE_OPEN,
                detail="showst=4 | onSale=True",
                release_date="2026-12-16",
                pub_desc="2026-12-16中国大陆上映",
                wish_count=1309000,
            ),
            douban_res=SourceResult(
                source="douban",
                ok=True,
                status=STATUS_SCHEDULED,
                detail="is_released=False",
                release_date="2026-12-16",
            ),
            news_res=SourceResult(source="news_rss", ok=True, detail="ok"),
            news_items=[
                NewsItem(title="最新资讯测试", link="https://example.com", pub_date="12-04 09:00", source="测试")
            ],
            checked_at="2026-12-04 10:00:00",
        )

        _, full_md = format_dingtalk_markdown(
            movie_cfg, cinemas, report_ok, {"last_wish": 1308005}, mode="alert_full", at_all=True
        )
        self.assertIn("寰映影城（静安大融城店）", full_md)
        self.assertIn("上海影城 SHO（新华路店）", full_md)
        self.assertIn("https://cinema.gaoliang.me/", full_md)
        self.assertIn("万达电影 App", full_md)
        self.assertIn("@所有人", full_md)

        _, brief_md = format_dingtalk_markdown(
            movie_cfg, cinemas, report_ok, {"last_wish": 1308005}, mode="daily_brief", at_all=False
        )
        self.assertIn("较上次 +995", brief_md)
        self.assertIn("猫眼影片页", brief_md)

        report_err = aggregate_report(
            maoyan_res=SourceResult(source="maoyan", ok=False, error="风控拦截"),
            douban_res=SourceResult(source="douban", ok=False, error="403"),
            news_res=SourceResult(source="news_rss", ok=True, detail="ok"),
            news_items=[],
            checked_at="2026-12-04 10:00:00",
        )
        self.assertEqual(report_err.overall_status, STATUS_UNKNOWN)
        _, err_md = format_dingtalk_markdown(
            movie_cfg, cinemas, report_err, {}, mode="error_alert", at_all=False
        )
        self.assertIn("未确认“未开预售”", err_md)
        self.assertIn("淘票票首页", err_md)
        self.assertIn("https://3asuka.github.io/avengers5-watch/", err_md)

    def test_v2_radar_url_with_and_without_amap_key(self) -> None:
        movie_cfg = load_movie_config(PROJECT_ROOT / "config" / "movie.toml")
        prev = os.environ.pop("AMAP_WEB_KEY", None)
        try:
            self.assertEqual(
                _build_v2_radar_url(movie_cfg),
                "https://3asuka.github.io/avengers5-watch/",
            )
            os.environ["AMAP_WEB_KEY"] = "YOUR_AMAP_WEB_SERVICE_KEY"
            self.assertEqual(
                _build_v2_radar_url(movie_cfg),
                "https://3asuka.github.io/avengers5-watch/",
            )
            os.environ["AMAP_WEB_KEY"] = "demo_amap_key_123456"
            self.assertEqual(
                _build_v2_radar_url(movie_cfg),
                "https://3asuka.github.io/avengers5-watch/#amap_key=demo_amap_key_123456",
            )
        finally:
            os.environ.pop("AMAP_WEB_KEY", None)
            if prev is not None:
                os.environ["AMAP_WEB_KEY"] = prev


if __name__ == "__main__":
    unittest.main()
