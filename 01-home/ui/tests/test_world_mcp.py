"""machine-world (scripts/anam_world_mcp.py): the world tools on the owner's own machine.

Offline tests: no network is touched. The guard tests matter most, because this
server reads links on the owner's PC and must never reach the home network,
Home Assistant, or Anam's own ports."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "anam_world_mcp.py"
_spec = importlib.util.spec_from_file_location("anam_world_mcp", _PATH)
world = importlib.util.module_from_spec(_spec)
sys.modules["anam_world_mcp"] = world
_spec.loader.exec_module(world)


def _public(_host):
    return ["93.184.216.34"]


class GuardTests(unittest.TestCase):
    def test_refuses_home_and_loopback(self):
        for url in (
            "http://localhost:8790/api/hub",
            "http://127.0.0.1:8811/tools/invoke",
            "http://[::1]/",
            "http://192.168.1.20:8123/",
            "http://10.0.0.5/",
            "http://172.16.4.4/",
            "http://169.254.169.254/latest/meta-data",
            "http://100.64.1.1/",
            "http://0.0.0.0/",
            "http://homeassistant.local:8123/",
            "http://router/",
            "http://[::ffff:127.0.0.1]/",
        ):
            with self.subTest(url=url):
                with self.assertRaises(world.BlockedURL):
                    world.check_public_url(url, resolver=_public)

    def test_refuses_a_public_name_that_resolves_home(self):
        with self.assertRaises(world.BlockedURL):
            world.check_public_url("http://sneaky.example.com/", resolver=lambda h: ["192.168.1.1"])
        with self.assertRaises(world.BlockedURL):
            world.check_public_url("http://mixed.example.com/",
                                   resolver=lambda h: ["93.184.216.34", "127.0.0.1"])

    def test_refuses_other_schemes_and_credentials(self):
        for url in ("file:///C:/Users/YOU/.claude.json", "ftp://example.com/x",
                    "https://user:pw@example.com/"):
            with self.subTest(url=url):
                with self.assertRaises(world.BlockedURL):
                    world.check_public_url(url, resolver=_public)

    def test_allows_the_public_internet(self):
        self.assertEqual(world.check_public_url("https://example.com/a?b=1", resolver=_public),
                         "https://example.com/a?b=1")

    def test_unresolvable_host_is_refused_not_crashed(self):
        def boom(_h):
            raise socket.gaierror("nope")
        with self.assertRaises(world.BlockedURL):
            world.check_public_url("https://no-such-host.example/", resolver=boom)


class RedirectTests(unittest.TestCase):
    def test_a_redirect_into_the_house_is_refused(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8790/api/secret"})

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                         follow_redirects=False) as client:
                return await world.fetch("https://example.com/", client=client, resolver=_public)

        with self.assertRaises(world.BlockedURL):
            asyncio.run(run())

    def test_public_redirect_is_followed_and_size_capped(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/start":
                return httpx.Response(301, headers={"location": "/page"})
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                                  text="<title>Hi</title><p>hello</p>")

        async def run(max_bytes):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                         follow_redirects=False) as client:
                return await world.fetch("https://example.com/start", client=client,
                                         resolver=_public, max_bytes=max_bytes)

        resp = asyncio.run(run(10_000))
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["final_url"], "https://example.com/page")
        self.assertIn("hello", resp["text"])
        with self.assertRaises(ValueError):
            asyncio.run(run(5))


class TimeTests(unittest.TestCase):
    def setUp(self):
        # A fictional home clock, so these tests don't depend on the shipped default.
        self._home_tz = world.HOME_TZ
        world.HOME_TZ = "America/New_York"
        self.addCleanup(setattr, world, "HOME_TZ", self._home_tz)

    def test_defaults_to_the_home_clock(self):
        # 2026-11-18 13:30 UTC is 8:30 AM Wednesday in New York.
        out = world.time_now("", now=datetime(2026, 11, 18, 13, 30, tzinfo=timezone.utc))
        self.assertEqual(out["timezone"], "America/New_York")
        self.assertEqual(out["date"], "2026-11-18")
        self.assertEqual(out["time"], "08:30:00")
        self.assertEqual(out["weekday"], "Wednesday")
        self.assertFalse(out["is_weekend"])

    def test_late_evening_is_still_the_home_day(self):
        # 03:00 UTC Thursday is still Wednesday night at home.
        out = world.time_now("local", now=datetime(2026, 11, 19, 3, 0, tzinfo=timezone.utc))
        self.assertEqual(out["weekday"], "Wednesday")
        utc = world.time_now("UTC", now=datetime(2026, 11, 19, 3, 0, tzinfo=timezone.utc))
        self.assertEqual(utc["weekday"], "Thursday")

    def test_unknown_zone_is_an_error(self):
        with self.assertRaises(Exception):
            world.time_now("Mars/Olympus_Mons")

    def test_calendar_does_not_slip_a_day(self):
        # A timezone slip once turned a Monday into a Sunday.
        out = world.calendar_info("2026-09-14", "local")
        self.assertEqual(out["weekday"], "Monday")
        self.assertEqual(out["tomorrow"], "2026-09-15")
        self.assertEqual(out["tomorrow_weekday"], "Tuesday")

    def test_calendar_rejects_bad_dates(self):
        for bad in ("2026-02-30", "18/11/2026", "2026-1-5"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    world.calendar_info(bad)

    def test_moon_matches_the_old_worker(self):
        # The answers the older hosted version of these tools gave for these
        # dates, so this local port keeps the same moon.
        expected = {
            "2026-11-18": ("First Quarter", False),
            "2026-11-24": ("Full Moon", True),
            "2026-11-25": ("Full Moon", True),
            "2026-12-01": ("Last Quarter", False),
        }
        for day, (phase, full) in expected.items():
            with self.subTest(day=day):
                out = world.calendar_info(day, "local")
                self.assertEqual(out["moon_phase"], phase)
                self.assertIs(out["full_moon_tonight"], full)


class ShapeTests(unittest.TestCase):
    def test_weather_shape_matches_the_old_worker(self):
        wx = {
            "timezone": "America/New_York",
            "current": {"time": "2026-11-18T08:15", "temperature_2m": 6.4, "apparent_temperature": -1.2,
                        "relative_humidity_2m": 64, "wind_speed_10m": 18.0, "is_day": 1, "weather_code": 0},
            "daily": {"time": ["2026-11-18", "2026-11-19", "2026-11-20"],
                      "weather_code": [0, 61, 3], "temperature_2m_max": [11, 6, 4],
                      "temperature_2m_min": [0, -2, 1], "sunrise": ["2026-11-18T06:52"],
                      "sunset": ["2026-11-18T16:34"]},
        }
        out = world.shape_weather(wx, 40.0, -75.0, {"name": "Home", "source": "configured_home_coordinates"})
        self.assertTrue(out["success"])
        self.assertEqual(out["current"]["weather"], "Clear sky")
        self.assertEqual(out["current"]["feels_like_c"], -1.2)
        self.assertIs(out["current"]["is_day"], True)
        self.assertEqual([d["weather"] for d in out["forecast_3d"]], ["Clear sky", "Slight rain", "Overcast"])
        self.assertEqual(out["sunrise"], "2026-11-18T06:52")
        self.assertEqual(out["location"]["timezone"], "America/New_York")
        # context_hooks and house_snapshot read these keys by name.
        for key in ("current", "forecast_3d", "location", "source"):
            self.assertIn(key, out)

    def test_short_daily_lists_do_not_crash(self):
        out = world.shape_weather({"daily": {"time": ["a", "b"], "weather_code": [0]}}, 0, 0, {})
        self.assertEqual(out["forecast_3d"][1]["weather_code"], None)

    def test_rss(self):
        xml = ("<rss><channel><title>Feed</title>"
               "<item><title>Fog &amp; frost</title><link>https://x/1</link>"
               "<pubDate>Wed, 18 Nov 2026</pubDate><source url='u'>Example News</source></item>"
               "<item><title></title></item>"
               "<item><title>Two</title><link>https://x/2</link></item></channel></rss>")
        items = world.parse_rss_items(xml, 10)
        self.assertEqual([i["title"] for i in items], ["Fog & frost", "Two"])
        self.assertEqual(items[0]["source"], "Example News")

    def test_page_text(self):
        html = ("<html><head><title> A  page </title><meta name='description' content='About it'>"
                "<script>bad()</script><style>.x{}</style></head><body><p>Hello &amp; welcome</p>"
                "<a href='/next'>n</a><a href='#top'>t</a><a href='mailto:a@b'>m</a></body></html>")
        self.assertEqual(world.extract_title(html), "A page")
        self.assertEqual(world.extract_meta_desc(html), "About it")
        text = world.extract_text(html)
        self.assertIn("Hello & welcome", text)
        self.assertNotIn("bad()", text)
        self.assertEqual(world.extract_links(html, "https://example.com/a/"), ["https://example.com/next"])


class ServerTests(unittest.TestCase):
    def test_all_eight_tools_keep_their_names(self):
        mcp = world.build_server()
        names = set(asyncio.run(mcp.get_tools()).keys())
        self.assertEqual(names, {
            "wt_time_now", "wt_calendar_info", "wt_weather_home", "wt_weather_current",
            "wt_web_read_url", "wt_web_view_image_url", "wt_news_search", "wt_news_trending",
        })


if __name__ == "__main__":
    unittest.main()
