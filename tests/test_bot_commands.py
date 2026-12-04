"""Unit tests for @bot command routing, cinema/hall search, and Maoyan day parser."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from src.bot_commands import (
    clean_command_text,
    filter_onsale_cinemas,
    handle_bot_command,
    load_premium_halls_json,
    search_premium_halls,
)
from src.config import load_cinemas_config, load_movie_config
from src.fetchers import parse_maoyan_cinema_search, parse_maoyan_onsale_cinemas
from src.models import (
    STATUS_PRESALE_OPEN,
    STATUS_SCHEDULED,
    MidnightCinema,
    OnSaleCinema,
    SourceResult,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class BotCommandsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.movie_cfg = load_movie_config(PROJECT_ROOT / "config" / "movie.toml")
        self.cinemas_cfg = load_cinemas_config(PROJECT_ROOT / "config" / "cinemas.toml")
        self.premium_halls = load_premium_halls_json(
            PROJECT_ROOT / "docs" / "data" / "shanghai_halls.json"
        )
        self.prev_state = {
            "last_status": STATUS_PRESALE_OPEN,
            "last_pub_desc": "2026-12-16 09:00中国大陆上映",
        }

    def test_clean_command_text(self) -> None:
        self.assertEqual(clean_command_text("@复联5哨兵   零点场 "), "零点场")
        self.assertEqual(clean_command_text("@Bot @Alice  查 大融城"), "查 大融城")
        self.assertEqual(clean_command_text("  预售  "), "预售")

    def test_search_premium_halls_on_real_json(self) -> None:
        self.assertEqual(len(self.premium_halls), 28)
        self.assertEqual(search_premium_halls(self.premium_halls, "大融城")[0]["id"], "huanying-darongcheng")
        self.assertEqual(search_premium_halls(self.premium_halls, "上海影城")[0]["id"], "shanghai-film-art-center")
        self.assertTrue(len(search_premium_halls(self.premium_halls, "杜比")) >= 5)
        self.assertTrue(len(search_premium_halls(self.premium_halls, "CINITY")) >= 4)
        self.assertTrue(len(search_premium_halls(self.premium_halls, "浦东")) >= 5)

    def test_parse_maoyan_onsale_cinemas(self) -> None:
        raw = [
            {
                "id": 28709,
                "nm": "幸福蓝海国际影城（上海招商花园城IMAX店）",
                "sellPrice": "39.9",
                "addr": "宝山区水产路2069号",
                "showTimes": "09:00 | 09:30",
                "tag": {"hallTypeVOList": [{"name": "IMAX厅"}, {"name": "杜比全景声厅"}]},
            },
            {"id": "bad", "nm": "Invalid"},
        ]
        parsed = parse_maoyan_onsale_cinemas(raw, play_date="2026-12-16", cinemas_cfg=self.cinemas_cfg)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].cinema_id, 28709)
        self.assertTrue(parsed[0].is_flagship)
        self.assertEqual(parsed[0].hall_types, ["IMAX厅", "杜比全景声厅"])

        imax_hits = filter_onsale_cinemas(parsed, "IMAX")
        self.assertEqual(len(imax_hits), 1)

    def test_parse_maoyan_cinema_search(self) -> None:
        payload = json.dumps(
            {
                "success": True,
                "cinemas": {
                    "list": [
                        {
                            "id": 25428,
                            "nm": "寰映影城（大融城激光IMAX店）",
                            "sellPrice": "55",
                            "addr": "静安区沪太路1111弄10号",
                        }
                    ]
                },
            }
        )
        items, err = parse_maoyan_cinema_search(payload, cinemas_cfg=self.cinemas_cfg)
        self.assertEqual(err, "")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].cinema_id, 25428)
        self.assertTrue(items[0].is_flagship)

    def _mock_fetchers(self, with_darongcheng: bool = False):
        day_list = [
            OnSaleCinema(
                cinema_id=28709,
                name="幸福蓝海国际影城（上海招商花园城IMAX店）",
                price="39.9",
                address="宝山区水产路2069号",
                show_times="09:00 | 09:30",
                hall_types=["IMAX厅"],
                play_date="2026-12-16",
                is_flagship=True,
            ),
            OnSaleCinema(
                cinema_id=51,
                name="上海金逸影城（静安大悦城店）",
                price="65",
                address="静安区西藏北路166号",
                show_times="10:00 | 13:00",
                hall_types=[],
                play_date="2026-12-16",
                is_flagship=False,
            ),
        ]
        if with_darongcheng:
            day_list.insert(
                0,
                OnSaleCinema(
                    cinema_id=1001,
                    name="寰映影城（静安大融城店）",
                    price="129",
                    address="静安区沪太路1111弄",
                    show_times="09:00 | 12:30",
                    hall_types=["IMAX厅", "杜比影院"],
                    play_date="2026-12-16",
                    is_flagship=True,
                ),
            )

        midnight_list = [
            MidnightCinema(
                cinema_id=51,
                name="上海金逸影城（静安大悦城店）",
                price="89.9",
                address="静安区西藏北路166号",
                show_times="次日00:05",
                hall_types=[],
                play_date="2026-12-15",
                is_flagship=False,
            )
        ]

        return {
            "maoyan": lambda cfg: SourceResult(
                source="maoyan",
                ok=True,
                status=STATUS_PRESALE_OPEN,
                detail="showst=4 | onSale=True",
                release_date="2026-12-16",
                pub_desc="2026-12-16 09:00中国大陆上映",
                wish_count=1316000,
            ),
            "douban": lambda cfg: SourceResult(
                source="douban",
                ok=True,
                status=STATUS_SCHEDULED,
                detail="is_released=False",
                release_date="2026-12-16",
            ),
            "midnight": lambda cfg, release_date="", cinemas_cfg=None: (
                SourceResult(source="maoyan_midnight", ok=True, detail="ok"),
                midnight_list,
                "2026-12-15",
            ),
            "day_cinemas": lambda cfg, day, cinemas_cfg=None, max_pages=1: (
                SourceResult(source="maoyan_day", ok=True, detail="ok"),
                88,
                day_list,
            ),
            "cinema_search": lambda cfg, kw, cinemas_cfg=None: (
                SourceResult(source="maoyan_search", ok=True, detail="ok"),
                [
                    OnSaleCinema(
                        cinema_id=25428,
                        name="寰映影城（大融城激光IMAX店）",
                        price="55",
                        address="静安区沪太路1111弄10号",
                        show_times="点击直达影院查看实时场次",
                        hall_types=[],
                        play_date="",
                        is_flagship=True,
                    )
                ]
                if "大融城" in kw
                else [],
            ),
        }

    def test_all_six_intents(self) -> None:
        fetchers = self._mock_fetchers(with_darongcheng=False)

        # 1. Help
        t_help, m_help = handle_bot_command(
            "@复联5 帮助", self.movie_cfg, self.cinemas_cfg, self.premium_halls, self.prev_state, fetchers
        )
        self.assertIn("指令菜单", t_help)
        self.assertIn("零点场", m_help)

        # 2. Radar
        prev_key = os.environ.get("AMAP_WEB_KEY")
        try:
            os.environ["AMAP_WEB_KEY"] = "test_key_abc"
            t_rad, m_rad = handle_bot_command(
                "雷达", self.movie_cfg, self.cinemas_cfg, self.premium_halls, self.prev_state, fetchers
            )
            self.assertIn("30km", t_rad)
            self.assertIn("#amap_key=test_key_abc", m_rad)
        finally:
            if prev_key is None:
                os.environ.pop("AMAP_WEB_KEY", None)
            else:
                os.environ["AMAP_WEB_KEY"] = prev_key

        # 3. Midnight
        t_mid, m_mid = handle_bot_command(
            "@bot 零点场", self.movie_cfg, self.cinemas_cfg, self.premium_halls, self.prev_state, fetchers
        )
        self.assertIn("零点场开售提醒", t_mid)
        self.assertIn("上海金逸影城（静安大悦城店）", m_mid)

        # 4. Guide
        t_guide, m_guide = handle_bot_command(
            "攻略", self.movie_cfg, self.cinemas_cfg, self.premium_halls, self.prev_state, fetchers
        )
        self.assertIn("攻略", t_guide)
        self.assertIn("上海影城 SHO", m_guide)

        # 5. Presale Overview
        t_pre, m_pre = handle_bot_command(
            "预售", self.movie_cfg, self.cinemas_cfg, self.premium_halls, self.prev_state, fetchers
        )
        self.assertIn("已开启正式预售", t_pre)
        self.assertIn("88 家", m_pre)
        self.assertIn("https://m.maoyan.com/cinema/movie/1474442", m_pre)

        # 6a. Keyword lookup when not in day_cinemas sample -> still shows cinema_search + hardware
        t_kw, m_kw = handle_bot_command(
            "查一下 大融城 放票了吗？",
            self.movie_cfg,
            self.cinemas_cfg,
            self.premium_halls,
            self.prev_state,
            fetchers,
        )
        self.assertIn("大融城", t_kw)
        self.assertIn("https://m.maoyan.com/shows/25428", m_kw)
        self.assertIn("暂未含「大融城」", m_kw)
        self.assertIn("25.88m × 13.46m", m_kw)

        # 6b. Keyword lookup when on sale -> lists price, showtimes, seat link
        t_hit, m_hit = handle_bot_command(
            "大融城",
            self.movie_cfg,
            self.cinemas_cfg,
            self.premium_halls,
            self.prev_state,
            self._mock_fetchers(with_darongcheng=True),
        )
        self.assertIn("寰映影城（静安大融城店）", m_hit)
        self.assertIn("129元起", m_hit)
        self.assertIn("https://m.maoyan.com/shows/1001", m_hit)

        # 6c. Premiere day overview
        t_prem, m_prem = handle_bot_command(
            "首映", self.movie_cfg, self.cinemas_cfg, self.premium_halls, self.prev_state, fetchers
        )
        self.assertIn("幸福蓝海国际影城", m_prem)

        # 6d. Graceful fallback when day_cinemas/midnight hit wind-control
        degraded = {
            **fetchers,
            "day_cinemas": lambda cfg, day, cinemas_cfg=None, max_pages=1: (
                SourceResult(source="maoyan_day", ok=False, error="疑似触发风控"),
                0,
                [],
            ),
            "midnight": lambda cfg, release_date="", cinemas_cfg=None: (
                SourceResult(source="maoyan_midnight", ok=False, error="疑似触发风控"),
                [],
                "2026-12-15",
            ),
        }
        _, m_deg = handle_bot_command(
            "大融城", self.movie_cfg, self.cinemas_cfg, self.premium_halls, self.prev_state, degraded
        )
        self.assertIn("https://m.maoyan.com/shows/25428", m_deg)
        self.assertIn("25.88m × 13.46m", m_deg)


if __name__ == "__main__":
    unittest.main()
