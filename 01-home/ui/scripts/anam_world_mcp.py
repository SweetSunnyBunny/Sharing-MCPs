"""machine-world: a small local MCP server for weather, time, news and public links.

Eight tools (weather, time, calendar and moon phase, news, reading a web page
or viewing a picture link). The Anam bridge starts it as a child process over
stdio; it is listed in mcp-servers.json as `machine-world`. The
tool names (wt_weather_home and the rest) match the cloud version, so hooks
and prompts that use them keep working.

- Times default to the house clock (WT_HOME_TZ, else ANAM_TIMEZONE, else UTC).
- Home weather uses WT_HOME_LAT / WT_HOME_LON / WT_HOME_LABEL. Until you set
  them, wt_weather_home says so instead of guessing a place.
- Reading a link happens on YOUR machine, which can see your home network. So
  every address is resolved and refused unless it is on the public internet,
  and every redirect is checked again.

Weather comes from Open-Meteo (no key). News comes from Google News RSS.
"""
from __future__ import annotations

import io
import ipaddress
import json
import os
import re
import socket
from datetime import date, datetime, timedelta, timezone
from html import unescape as _html_unescape
from typing import Any
from urllib.parse import quote, urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx

HOME_TZ = (os.environ.get("WT_HOME_TZ") or os.environ.get("ANAM_TIMEZONE") or "UTC").strip()
_HOME_LAT_RAW = os.environ.get("WT_HOME_LAT", "").strip()
_HOME_LON_RAW = os.environ.get("WT_HOME_LON", "").strip()
HOME_LAT = float(_HOME_LAT_RAW) if _HOME_LAT_RAW else None
HOME_LON = float(_HOME_LON_RAW) if _HOME_LON_RAW else None
HOME_LABEL = os.environ.get("WT_HOME_LABEL", "Home")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) anam-machine-world/1.0"


def _home_unset() -> dict | None:
    """A plain answer when no home coordinates are configured, else None."""
    if HOME_LAT is None or HOME_LON is None:
        return {"error": "No home location is set. Put WT_HOME_LAT and WT_HOME_LON "
                         "(and optionally WT_HOME_LABEL) in the machine-world server's env, "
                         "or ask for the weather in a named place."}
    return None
TIMEOUT_S = 25.0
MAX_TEXT_BYTES = 5 * 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 5

WMO_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    56: "Light freezing drizzle", 57: "Dense freezing drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Slight snow fall", 73: "Moderate snow fall", 75: "Heavy snow fall", 77: "Snow grains",
    80: "Slight rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    85: "Slight snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with slight hail", 99: "Thunderstorm with heavy hail",
}

GNEWS_CATEGORIES = {
    "top": "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en",
    "world": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx1YlY4U0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en",
    "technology": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGRqTVhZU0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en",
    "science": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRFp0Y1RjU0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en",
    "business": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNRGx6TVdZU0FtVnVHZ0pWVXlnQVAB?hl=en-US&gl=US&ceid=US:en",
    "health": "https://news.google.com/rss/topics/CAAqIQgKIhtDQkFTRGdvSUwyMHZNR3QwTlRFU0FtVnVLQUFQAQ?hl=en-US&gl=US&ceid=US:en",
}


def _j(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------- time & moon

def resolve_tz(name: str | None) -> str:
    """'' / 'local' / 'home' mean the house clock. Anything else must be a real IANA name."""
    raw = (name or "").strip()
    if raw.lower() in ("", "local", "home"):
        return HOME_TZ
    ZoneInfo(raw)  # raises on an unknown zone, which is the honest answer
    return raw


def weather_desc(code: Any) -> str:
    if code is None:
        return "Unknown"
    return WMO_CODES.get(code, f"Unknown weather code {code}")


_MOON_REF = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
_SYNODIC = 29.53058867


def moon_phase_fraction(civil_day: date) -> float:
    """0 = new, 0.5 = full. Measured at noon UTC of the given civil day."""
    target = datetime(civil_day.year, civil_day.month, civil_day.day, 12, tzinfo=timezone.utc)
    days = (target - _MOON_REF).total_seconds() / 86400
    return (days % _SYNODIC) / _SYNODIC


def moon_phase_name(phase: float) -> str:
    bounds = [
        (0.0625, "New Moon"), (0.1875, "Waxing Crescent"), (0.3125, "First Quarter"),
        (0.4375, "Waxing Gibbous"), (0.5625, "Full Moon"), (0.6875, "Waning Gibbous"),
        (0.8125, "Last Quarter"), (0.9375, "Waning Crescent"), (1.0, "New Moon"),
    ]
    for threshold, name in bounds:
        if phase < threshold:
            return name
    return "New Moon"


def is_full_moon(civil_day: date) -> bool:
    return abs(moon_phase_fraction(civil_day) - 0.5) <= 0.03


def time_now(timezone_name: str = "", now: datetime | None = None) -> dict:
    tz = resolve_tz(timezone_name)
    current = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(tz))
    weekday = current.strftime("%A")
    return {
        "success": True,
        "timezone": tz,
        "iso": current.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "date": current.strftime("%Y-%m-%d"),
        "time": current.strftime("%H:%M:%S"),
        "weekday": weekday,
        "is_weekend": weekday in ("Saturday", "Sunday"),
        "moon_phase": moon_phase_name(moon_phase_fraction(current.date())),
        "full_moon_tonight": is_full_moon(current.date()),
    }


def calendar_info(date_iso: str = "", timezone_name: str = "", now: datetime | None = None) -> dict:
    tz = resolve_tz(timezone_name)
    requested = (date_iso or "").strip()
    if requested:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", requested):
            raise ValueError("date_iso must use YYYY-MM-DD")
        try:
            day = date.fromisoformat(requested)
        except ValueError as exc:
            raise ValueError("date_iso is not a valid calendar date") from exc
    else:
        day = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(tz)).date()
    tomorrow = day + timedelta(days=1)
    weekday = day.strftime("%A")
    return {
        "success": True,
        "timezone": tz,
        "date": day.isoformat(),
        "weekday": weekday,
        "is_weekend": weekday in ("Saturday", "Sunday"),
        "tomorrow": tomorrow.isoformat(),
        "tomorrow_weekday": tomorrow.strftime("%A"),
        "moon_phase": moon_phase_name(moon_phase_fraction(day)),
        "full_moon_tonight": is_full_moon(day),
    }


# ---------------------------------------------------------------- public-internet guard

_BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".home.arpa", ".corp")


class BlockedURL(ValueError):
    pass


def _resolve(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({info[4][0] for info in infos})


def check_public_url(url: str, resolver=_resolve) -> str:
    """Refuse anything that is not plain http(s) to the public internet.

    This runs on your own PC, so a link must never be able to reach your
    router, Home Assistant, Anam's own ports, or anything else at home."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise BlockedURL("Only http/https URLs allowed")
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise BlockedURL("URL must include a host")
    if parsed.username or parsed.password:
        raise BlockedURL("URLs with a username or password are not allowed")
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES) or "." not in host and ":" not in host:
        raise BlockedURL("Localhost/private URLs not allowed")
    try:
        addrs = [host] if _is_ip(host) else resolver(host)
    except socket.gaierror as exc:
        raise BlockedURL(f"Could not resolve host: {host}") from exc
    if not addrs:
        raise BlockedURL(f"Could not resolve host: {host}")
    for addr in addrs:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            ip = mapped
        if not ip.is_global or ip.is_multicast:
            raise BlockedURL("Localhost/private URLs not allowed")
    return url


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


async def fetch(url: str, *, max_bytes: int = MAX_TEXT_BYTES, check: bool = True,
                client: httpx.AsyncClient | None = None, resolver=_resolve) -> dict:
    """GET with a byte cap. Redirects are followed by hand so each hop is checked."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False,
                                         headers={"User-Agent": USER_AGENT})
    try:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            if check:
                check_public_url(current, resolver=resolver)
            async with client.stream("GET", current) as resp:
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    current = urljoin(current, resp.headers["location"])
                    continue
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ValueError(f"Response larger than {max_bytes // (1024 * 1024)} MB")
                ctype = resp.headers.get("content-type", "")
                charset = resp.charset_encoding or "utf-8"
                return {
                    "status": resp.status_code,
                    "ok": 200 <= resp.status_code < 300,
                    "content_type": ctype,
                    "bytes": bytes(body),
                    "text": bytes(body).decode(charset, errors="replace"),
                    "final_url": current,
                }
        raise ValueError(f"Too many redirects (more than {MAX_REDIRECTS})")
    finally:
        if own:
            await client.aclose()


# ---------------------------------------------------------------- page text

def html_unescape(s: str) -> str:
    return _html_unescape(s)


def extract_title(html: str) -> str:
    m = re.search(r"<title[^>]*>([\s\S]*?)</title>", html, re.I)
    return html_unescape(re.sub(r"\s+", " ", m.group(1)).strip()) if m else ""


def extract_meta_desc(html: str) -> str:
    m = (re.search(r"<meta[^>]+name=['\"]description['\"][^>]+content=['\"]([\s\S]*?)['\"]", html, re.I)
         or re.search(r"<meta[^>]+property=['\"]og:description['\"][^>]+content=['\"]([\s\S]*?)['\"]", html, re.I))
    return html_unescape(re.sub(r"\s+", " ", m.group(1)).strip()) if m else ""


def extract_text(html: str) -> str:
    t = re.sub(r"<script\b[\s\S]*?</script>", " ", html, flags=re.I)
    t = re.sub(r"<style\b[\s\S]*?</style>", " ", t, flags=re.I)
    t = re.sub(r"<noscript\b[\s\S]*?</noscript>", " ", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html_unescape(t)).strip()


def extract_links(html: str, base_url: str, limit: int = 40) -> list[str]:
    links: list[str] = []
    for m in re.finditer(r"<a[^>]+href=['\"]([^'\"]*)['\"]", html, re.I):
        href = m.group(1)
        if href.startswith("#"):
            continue
        absolute = urljoin(base_url, html_unescape(href))
        if absolute.startswith("http"):
            links.append(absolute)
        if len(links) >= limit:
            break
    return links


def parse_rss_items(xml: str, max_items: int = 10) -> list[dict]:
    items = []
    for chunk in re.split(r"<item[^>]*>", xml, flags=re.I)[1:max_items + 1]:
        title_m = re.search(r"<title>([\s\S]*?)</title>", chunk, re.I)
        title = html_unescape(title_m.group(1).strip()) if title_m else ""
        if not title:
            continue
        link_m = re.search(r"<link>([\s\S]*?)</link>", chunk, re.I)
        pub_m = re.search(r"<pubDate>([\s\S]*?)</pubDate>", chunk, re.I)
        src_m = re.search(r"<source[^>]*>([\s\S]*?)</source>", chunk, re.I)
        items.append({
            "title": title,
            "link": link_m.group(1).strip() if link_m else "",
            "published": pub_m.group(1).strip() if pub_m else "",
            "source": html_unescape(src_m.group(1).strip()) if src_m else "",
        })
    return items


def _clamp_results(value: Any, default: int = 8) -> int:
    try:
        n = int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        n = default
    return max(1, min(n or default, 20))


# ---------------------------------------------------------------- weather

def shape_weather(wx: dict, lat: float, lon: float, location: dict) -> dict:
    current = wx.get("current") or {}
    daily = wx.get("daily") or {}
    codes = daily.get("weather_code") or []
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []

    def at(seq, i):
        return seq[i] if i < len(seq) else None

    forecast = [{
        "date": day,
        "weather_code": at(codes, i),
        "weather": weather_desc(at(codes, i)),
        "temp_max_c": at(tmax, i),
        "temp_min_c": at(tmin, i),
    } for i, day in enumerate((daily.get("time") or [])[:3])]
    return {
        "success": True,
        "location": {**location, "latitude": lat, "longitude": lon, "timezone": wx.get("timezone")},
        "current": {
            "time": current.get("time"),
            "temperature_c": current.get("temperature_2m"),
            "feels_like_c": current.get("apparent_temperature"),
            "humidity_percent": current.get("relative_humidity_2m"),
            "wind_kmh": current.get("wind_speed_10m"),
            "is_day": bool(current.get("is_day")),
            "weather_code": current.get("weather_code"),
            "weather": weather_desc(current.get("weather_code")),
        },
        "forecast_3d": forecast,
        "sunrise": at(daily.get("sunrise") or [], 0),
        "sunset": at(daily.get("sunset") or [], 0),
        "source": "Open-Meteo",
    }


async def weather_for_coords(lat: float, lon: float, location: dict) -> dict:
    url = ("https://api.open-meteo.com/v1/forecast"
           f"?latitude={lat}&longitude={lon}&timezone=auto"
           "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset"
           "&forecast_days=3")
    resp = await fetch(url, max_bytes=1024 * 1024, check=False)
    if not resp["ok"]:
        return {"success": False, "error": f"Open-Meteo answered HTTP {resp['status']}"}
    return shape_weather(json.loads(resp["text"]), lat, lon, location)


def _home_location() -> dict:
    return {"name": HOME_LABEL, "source": "configured_home_coordinates"}


# ---------------------------------------------------------------- the server

def build_server():
    from fastmcp import FastMCP
    from fastmcp.utilities.types import Image

    mcp = FastMCP("machine-world")

    @mcp.tool
    def wt_time_now(timezone_name: str = "") -> str:
        """Current date, time, weekday and moon phase. Defaults to the house clock; pass an IANA name like 'UTC' or 'Asia/Tokyo' for elsewhere."""
        return _j(time_now(timezone_name))

    @mcp.tool
    def wt_calendar_info(date_iso: str = "", timezone_name: str = "") -> str:
        """Weekday, tomorrow, and moon phase for a date (YYYY-MM-DD, default today on the house clock)."""
        return _j(calendar_info(date_iso, timezone_name))

    @mcp.tool
    async def wt_weather_home() -> str:
        """Weather at home right now plus a 3-day forecast, sunrise and sunset (Open-Meteo). Temperatures are Celsius: convert if the owner uses Fahrenheit."""
        unset = _home_unset()
        if unset:
            return _j(unset)
        return _j(await weather_for_coords(HOME_LAT, HOME_LON, _home_location()))

    @mcp.tool
    async def wt_weather_current(location: str = "") -> str:
        """Weather and a 3-day forecast for any place by name (a city, a town). Leave location empty for home. Temperatures are Celsius."""
        loc = (location or "").strip()
        if not loc:
            unset = _home_unset()
            if unset:
                return _j(unset)
            return _j(await weather_for_coords(HOME_LAT, HOME_LON, _home_location()))
        geo_url = ("https://geocoding-api.open-meteo.com/v1/search"
                   f"?name={quote(loc)}&count=1&language=en&format=json")
        resp = await fetch(geo_url, max_bytes=512_000, check=False)
        results = (json.loads(resp["text"]) or {}).get("results") or [] if resp["ok"] else []
        if not results:
            return _j({"success": False, "error": f"Location not found: {loc}"})
        place = results[0]
        return _j(await weather_for_coords(place["latitude"], place["longitude"], {
            "name": place.get("name"), "admin1": place.get("admin1"),
            "country": place.get("country"), "source": "geocoded_location",
        }))

    @mcp.tool
    async def wt_web_read_url(url: str, max_chars: int = 12000, include_links: bool = True) -> str:
        """Fetch a public web page and return its title, description, readable text and links. Public internet only: nothing at home can be reached."""
        try:
            limit = max(1000, min(int(max_chars or 12000), 80000))
            resp = await fetch(url)
        except (BlockedURL, ValueError, httpx.HTTPError) as exc:
            return _j({"success": False, "url": url, "error": str(exc) or type(exc).__name__})
        ctype = resp["content_type"].lower()
        if "text/html" not in ctype and "application/xhtml+xml" not in ctype:
            snippet = resp["text"][:limit]
            return _j({"success": resp["ok"], "status": resp["status"], "url": resp["final_url"],
                       "content_type": ctype, "title": "", "description": "", "text": snippet,
                       "text_length": len(snippet), "links": []})
        html = resp["text"]
        text = extract_text(html)[:limit]
        return _j({
            "success": resp["ok"], "status": resp["status"], "url": resp["final_url"], "content_type": ctype,
            "title": extract_title(html), "description": extract_meta_desc(html),
            "text": text, "text_length": len(text),
            "links": extract_links(html, resp["final_url"], 40) if include_links else [],
        })

    @mcp.tool
    async def wt_web_view_image_url(url: str):
        """Fetch a public image link and SEE it: the picture itself comes back. Large pictures are scaled to fit 2048 px."""
        try:
            resp = await fetch(url, max_bytes=MAX_IMAGE_BYTES)
        except (BlockedURL, ValueError, httpx.HTTPError) as exc:
            return _j({"success": False, "url": url, "error": str(exc) or type(exc).__name__})
        if not resp["ok"]:
            return _j({"success": False, "url": url, "error": f"HTTP {resp['status']}"})
        ctype = resp["content_type"].split(";")[0].strip().lower()
        if not ctype.startswith("image/"):
            return _j({"success": False, "url": url, "error": f"Not an image: {ctype or 'unknown type'}"})
        data, fmt = fit_image(resp["bytes"], ctype)
        summary = _j({"success": True, "url": resp["final_url"], "content_type": ctype,
                      "size_bytes": len(resp["bytes"])})
        return [summary, Image(data=data, format=fmt)]

    @mcp.tool
    async def wt_news_search(query: str, max_results: int = 8) -> str:
        """Search Google News for articles about something. Returns titles, links, sources and dates."""
        n = _clamp_results(max_results)
        resp = await fetch(f"https://news.google.com/rss/search?q={quote(query)}&hl=en-US&gl=US&ceid=US:en",
                           check=False)
        items = parse_rss_items(resp["text"], n) if resp["ok"] else []
        return _j({"success": resp["ok"], "query": query, "result_count": len(items), "articles": items})

    @mcp.tool
    async def wt_news_trending(category: str = "technology", max_results: int = 8) -> str:
        """Trending Google News headlines by category: top, world, technology, science, business, health."""
        n = _clamp_results(max_results)
        cat = (category or "technology").strip().lower()
        rss = GNEWS_CATEGORIES.get(cat)
        if not rss:
            return _j({"success": False,
                       "error": f"Unknown category '{cat}'. Available: {', '.join(GNEWS_CATEGORIES)}"})
        resp = await fetch(rss, check=False)
        items = parse_rss_items(resp["text"], n) if resp["ok"] else []
        return _j({"success": resp["ok"], "category": cat, "result_count": len(items), "articles": items})

    return mcp


def fit_image(raw: bytes, content_type: str, max_side: int = 2048) -> tuple[bytes, str]:
    """Return (bytes, format). Small pictures pass through; big ones are scaled down."""
    fmt = content_type.split("/", 1)[-1].replace("jpg", "jpeg") or "png"
    if len(raw) <= 1_500_000 and fmt in ("png", "jpeg", "gif", "webp"):
        try:
            from PIL import Image as PILImage
            with PILImage.open(io.BytesIO(raw)) as im:
                if max(im.size) <= max_side:
                    return raw, fmt
        except Exception:
            return raw, fmt
    from PIL import Image as PILImage
    with PILImage.open(io.BytesIO(raw)) as im:
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        if im.mode in ("RGBA", "LA", "P"):
            im.convert("RGBA").save(out, format="PNG", optimize=True)
            return out.getvalue(), "png"
        im.convert("RGB").save(out, format="JPEG", quality=85)
        return out.getvalue(), "jpeg"


if __name__ == "__main__":
    build_server().run(transport="stdio")
