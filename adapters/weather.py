import json
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from time import monotonic

import httpx

from .common import page, public_bytes, text

CITIES = json.loads(Path(__file__).with_name("weather_cities.json").read_text(encoding="utf8"))
CHINA = timezone(timedelta(hours=8))


@lru_cache(maxsize=128)
def load(code, period):
    url = f"https://www.weather.com.cn/weather/{code}.shtml"
    soup = page(url)
    stamp = soup.select_one("#fc_3h_internal_update_time, #fc_24h_internal_update_time")
    if not stamp:
        return {}
    issued = datetime.strptime(re.sub(r"\D", "", stamp.get("value", ""))[:8], "%Y%m%d").date()
    today = datetime.now(CHINA).date()
    if not today - timedelta(days=1) <= issued <= today:
        return {}
    result = {}
    alerts = [text(link) for link in soup.select('.alarm a, .warn a, a[href*="alarminfo"]') if "预警" in text(link) and len(text(link)) > 3]
    for index, row in enumerate(soup.select("ul.t.clearfix > li.sky")[:7]):
        date = issued + timedelta(days=index)
        if not re.match(rf"^0?{date.day}日", text(row.h1)) or date < today:
            continue
        condition = text(row.select_one(".wea"))
        wind = "转".join(dict.fromkeys(node["title"] for node in row.select(".win span[title]")))
        fields = [condition, text(row.select_one(".tem span")), text(row.select_one(".tem i")), wind, text(row.select_one(".win i"))]
        if any(fields):
            result[date.isoformat()] = dict(zip(("condition","high","low","wind","force"),fields),
                                            rain=condition if "雨" in condition else None,
                                            alerts=alerts if date == today else [], url=url)
    return result


@lru_cache(maxsize=2)
def warning_feed(period):
    # This is the national feed used by the public China Weather warning map.
    data = json.loads(public_bytes("https://forecast.weather.com.cn/api/v1/traffic/alarm/alarmMap"))
    warnings = []
    for row in data["result"]["data"]:
        if not isinstance(row, list) or len(row) < 7 or not isinstance(row[6], str):
            continue
        match = re.fullmatch(r"(\d{5,9})-(\d{14})-\d+\.html", str(row[1]))
        if match and "预警" in row[6]:
            warnings.append((match[1], row[0], row[6], row[1]))
    return warnings


def forecast(city):
    name = city.removesuffix("市")
    code = CITIES.get(name)
    if not code:
        return {}
    days = load(code, int(monotonic() // 1200)).copy()
    today = datetime.now(CHINA).date().isoformat()
    if today in days:
        try:
            current = [dict(title=title, url="https://www.weather.com.cn/alarm/newalarmcontent.shtml?file=" + filename)
                       for station, area, title, filename in warning_feed(int(monotonic() // 600))
                       if code.startswith(station) and isinstance(area, str) and name in area]
        except (httpx.HTTPError, TypeError, KeyError, ValueError):
            current = []
        days[today] = dict(days[today], warnings=current[:5])
    return days
