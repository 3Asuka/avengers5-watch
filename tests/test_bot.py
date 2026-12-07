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
from unittest.mock import patch

from src.config import load_cinemas_config, load_movie_config
from src.detector import (
    StateStore,
    aggregate_report,
    decide_midnight_watch,
    decide_notification,
    evaluate_news_hint,
)
from src.dingtalk import build_signed_webhook_url
from src.fetchers import (
    fetch_maoyan_midnight,
    is_flagship_midnight_cinema,
    parse_douban_payload,
    parse_maoyan_midnight_cinemas,
    parse_maoyan_payload,
    parse_news_rss_xml,
)
from src.formatter import _build_v2_radar_url, format_dingtalk_markdown
from src.models import (
    STATUS_PRESALE_OPEN,
    STATUS_RELEASED,
    STATUS_SCHEDULED,
    STATUS_UNKNOWN,
    STATUS_UNSCHEDULED,
    MidnightCinema,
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


class MidnightMonitoringTests(unittest.TestCase):
    def test_parse_midnight_cinemas_and_flagship_detection(self) -> None:
        cinemas_cfg = load_cinemas_config(PROJECT_ROOT / "config" / "cinemas.toml")
        payload = json.dumps(
            {
                "paging": {"hasMore": False},
                "cinemas": [
                    {
                        "id": 51,
                        "nm": "上海金逸影城（静安大悦城店）",
                        "sellPrice": "89.9",
                        "addr": "静安区西藏北路166号",
                        "showTimes": "次日00:05",
                        "tag": {"hallTypeVOList": []},
                    },
                    {
                        "id": 1001,
                        "nm": "寰映影城（静安大融城店）",
                        "sellPrice": "139",
                        "addr": "静安区沪太路1111弄",
                        "showTimes": "次日00:00",
                        "tag": {"hallTypeVOList": [{"name": "IMAX厅"}, {"name": "杜比影院"}]},
                    },
                    {
                        "id": 2002,
                        "nm": "某普通影城（非零点时段）",
                        "sellPrice": "45",
                        "addr": "浦东新区",
                        "showTimes": "09:30 | 12:15",
                        "tag": {"hallTypeVOList": []},
                    },
                ],
            }
        )
        items, has_more, err = parse_maoyan_midnight_cinemas(
            payload, play_date="2026-12-15", only_after_midnight=False, cinemas_cfg=cinemas_cfg
        )
        self.assertEqual(err, "")
        self.assertFalse(has_more)
        self.assertEqual([c.cinema_id for c in items], [51, 1001])
        self.assertFalse(items[0].is_flagship)
        self.assertTrue(items[1].is_flagship)
        self.assertEqual(items[1].hall_types, ["IMAX厅", "杜比影院"])

        # Release-day midnight check should ONLY keep 00:xx shows
        items_rel, _, _ = parse_maoyan_midnight_cinemas(
            json.dumps(
                {
                    "paging": {"hasMore": False},
                    "cinemas": [
                        {"id": 1, "nm": "A", "showTimes": "09:00 | 12:00", "tag": {}},
                        {"id": 2, "nm": "B", "showTimes": "00:05 | 09:00", "tag": {}},
                    ],
                }
            ),
            play_date="2026-12-16",
            only_after_midnight=True,
        )
        self.assertEqual([c.cinema_id for c in items_rel], [2])

        self.assertFalse(is_flagship_midnight_cinema("苏宁影城（五角场杜比全景声店）", ["杜比全景声厅"]))
        self.assertTrue(is_flagship_midnight_cinema("万达影城（五角场万达广场店）", []))

    def test_midnight_state_routing_and_dedup(self) -> None:
        ordinary = MidnightCinema(
            cinema_id=51,
            name="上海金逸影城（静安大悦城店）",
            price="89.9",
            address="静安区西藏北路166号",
            show_times="次日00:05",
            is_flagship=False,
        )
        ordinary2 = MidnightCinema(
            cinema_id=52,
            name="另一家普通影院",
            price="79.9",
            address="徐汇区",
            show_times="次日00:05",
            is_flagship=False,
        )
        flagship = MidnightCinema(
            cinema_id=1001,
            name="寰映影城（静安大融城店）",
            price="139",
            address="静安区沪太路1111弄",
            show_times="次日00:00",
            hall_types=["IMAX厅"],
            is_flagship=True,
        )

        def make_report(cinemas_list, prev_state):
            return aggregate_report(
                maoyan_res=SourceResult(source="maoyan", ok=True, status=STATUS_PRESALE_OPEN),
                douban_res=SourceResult(source="douban", ok=True, status=STATUS_SCHEDULED),
                news_res=SourceResult(source="news_rss", ok=True, detail="ok"),
                news_items=[],
                checked_at="2026-12-04 11:05:00",
                midnight_res=SourceResult(source="maoyan_midnight", ok=True, detail="ok"),
                midnight_cinemas=cinemas_list,
                midnight_date="2026-12-15",
                prev_state=prev_state,
            )

        # 1. First detection of midnight screenings -> midnight_alert + isAtAll=True
        prev1 = {"last_status": STATUS_PRESALE_OPEN, "last_alerted_status": STATUS_PRESALE_OPEN}
        rep1 = make_report([ordinary], prev1)
        self.assertEqual(decide_notification(rep1, prev1), ("midnight_alert", True))

        # 2. Same list next time -> daily_brief (no spam)
        prev2 = {**prev1, "midnight_alerted": True, "known_midnight_ids": [51]}
        rep2 = make_report([ordinary], prev2)
        self.assertEqual(decide_notification(rep2, prev2), ("daily_brief", False))

        # 3. New ordinary cinema added -> midnight_alert without @all
        rep3 = make_report([ordinary, ordinary2], prev2)
        self.assertEqual([c.cinema_id for c in rep3.new_midnight_cinemas], [52])
        self.assertEqual(decide_notification(rep3, prev2), ("midnight_alert", False))

        # 4. New flagship IMAX/Dolby cinema added -> midnight_alert WITH @all
        prev4 = {**prev1, "midnight_alerted": True, "known_midnight_ids": [51, 52]}
        rep4 = make_report([ordinary, ordinary2, flagship], prev4)
        self.assertEqual(decide_notification(rep4, prev4), ("midnight_alert", True))

        # 5. StateStore persists midnight_alerted & known_midnight_ids
        with tempfile.TemporaryDirectory() as tmpdir:
            store = StateStore(Path(tmpdir) / "state.json")
            saved = store.save(rep4, mode="midnight_alert", prev_state=prev4)
            self.assertTrue(saved["midnight_alerted"])
            self.assertEqual(saved["known_midnight_ids"], [51, 52, 1001])

        # 6. Formatter renders midnight_alert cleanly
        movie_cfg = load_movie_config(PROJECT_ROOT / "config" / "movie.toml")
        cinemas_cfg = load_cinemas_config(PROJECT_ROOT / "config" / "cinemas.toml")
        title, md = format_dingtalk_markdown(
            movie_cfg, cinemas_cfg, rep4, prev4, mode="midnight_alert", at_all=True
        )
        self.assertIn("零点场开售提醒", title)
        self.assertIn("寰映影城（静安大融城店）", md)
        self.assertIn("https://m.maoyan.com/shows/1001", md)
        self.assertIn("https://m.maoyan.com/cinema/movie/1474442", md)

    def test_midnight_watch_silent_skip_and_error_throttling(self) -> None:
        ordinary = MidnightCinema(
            cinema_id=51,
            name="上海金逸影城（静安大悦城店）",
            price="89.9",
            address="静安区",
            show_times="次日00:05",
            is_flagship=False,
        )
        ordinary2 = MidnightCinema(
            cinema_id=52,
            name="另一家普通影院",
            price="79.9",
            address="徐汇区",
            show_times="次日00:05",
            is_flagship=False,
        )
        flagship = MidnightCinema(
            cinema_id=1001,
            name="寰映影城（静安大融城店）",
            price="139",
            address="静安区",
            show_times="次日00:00",
            hall_types=["IMAX厅"],
            is_flagship=True,
        )

        def make_watch_report(cinemas_list, prev_state, midnight_ok=True):
            m_res = (
                SourceResult(source="maoyan_midnight", ok=True, detail="ok")
                if midnight_ok
                else SourceResult(source="maoyan_midnight", ok=False, error="timeout")
            )
            return aggregate_report(
                maoyan_res=SourceResult(source="maoyan", ok=True, status=STATUS_PRESALE_OPEN),
                douban_res=SourceResult(source="douban", ok=True, status=STATUS_SCHEDULED),
                news_res=SourceResult(source="news_rss", ok=True, detail="ok"),
                news_items=[],
                checked_at="2026-12-04 11:35:00",
                midnight_res=m_res,
                midnight_cinemas=cinemas_list,
                midnight_date="2026-12-15",
                prev_state=prev_state,
            )

        base = {"last_status": STATUS_PRESALE_OPEN, "last_alerted_status": STATUS_PRESALE_OPEN}

        # 0 cinemas -> silent skip
        self.assertEqual(decide_midnight_watch(make_watch_report([], base), base), ("skip", False))

        # First opening -> alert with @all
        self.assertEqual(
            decide_midnight_watch(make_watch_report([ordinary], base), base),
            ("midnight_alert", True),
        )

        # No new additions -> silent skip
        alerted = {**base, "midnight_alerted": True, "known_midnight_ids": [51]}
        self.assertEqual(
            decide_midnight_watch(make_watch_report([ordinary], alerted), alerted),
            ("skip", False),
        )

        # New ordinary cinema -> alert without @all
        self.assertEqual(
            decide_midnight_watch(make_watch_report([ordinary, ordinary2], alerted), alerted),
            ("midnight_alert", False),
        )

        # New flagship cinema -> alert WITH @all
        self.assertEqual(
            decide_midnight_watch(make_watch_report([ordinary, flagship], alerted), alerted),
            ("midnight_alert", True),
        )

        # Error throttling: 1st & 2nd consecutive errors -> skip, 3rd -> error_alert, 4th -> skip
        with tempfile.TemporaryDirectory() as tmpdir:
            store = StateStore(Path(tmpdir) / "state.json")
            st = dict(alerted)

            r1 = make_watch_report([], st, midnight_ok=False)
            self.assertEqual(decide_midnight_watch(r1, st), ("skip", False))
            st = store.save(r1, mode="skip", prev_state=st)
            self.assertEqual(st["consecutive_midnight_errors"], 1)

            r2 = make_watch_report([], st, midnight_ok=False)
            self.assertEqual(decide_midnight_watch(r2, st), ("skip", False))
            st = store.save(r2, mode="skip", prev_state=st)
            self.assertEqual(st["consecutive_midnight_errors"], 2)

            r3 = make_watch_report([], st, midnight_ok=False)
            self.assertEqual(decide_midnight_watch(r3, st), ("error_alert", False))
            st = store.save(r3, mode="error_alert", prev_state=st)
            self.assertEqual(st["consecutive_midnight_errors"], 3)

            r4 = make_watch_report([], st, midnight_ok=False)
            self.assertEqual(decide_midnight_watch(r4, st), ("skip", False))

            # Recovery resets consecutive_midnight_errors back to 0
            r_ok = make_watch_report([ordinary], st, midnight_ok=True)
            st = store.save(r_ok, mode="skip", prev_state=st)
            self.assertEqual(st["consecutive_midnight_errors"], 0)

    def test_fetch_maoyan_midnight_single_day_default(self) -> None:
        movie_cfg = load_movie_config(PROJECT_ROOT / "config" / "movie.toml")
        with patch("src.fetchers._query_maoyan_day_raw", return_value=([], 0)) as mock_query:
            res_default, items_default, m_date = fetch_maoyan_midnight(
                movie_cfg, release_date="2026-12-16", cache_path=None
            )
            self.assertTrue(res_default.ok)
            self.assertEqual(items_default, [])
            self.assertEqual(m_date, "2026-12-15")
            self.assertEqual(mock_query.call_count, 1)
            self.assertEqual(mock_query.call_args_list[0].args[2], "2026-12-15")

            mock_query.reset_mock()
            res_opt, _, _ = fetch_maoyan_midnight(
                movie_cfg, release_date="2026-12-16", cache_path=None, include_release_day=True
            )
            self.assertTrue(res_opt.ok)
            self.assertEqual(mock_query.call_count, 2)
            self.assertEqual([c.args[2] for c in mock_query.call_args_list], ["2026-12-15", "2026-12-16"])


if __name__ == "__main__":
    unittest.main()
