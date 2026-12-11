"""Read public event listings in provider preference order. Dates use the venue's local calendar."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from time import monotonic
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import httpx

from ..planning.models import Place
from .common import evidence, identity, normalized, page, text

SHOWSTART_CITIES = json.loads(Path(__file__).with_name("showstart_cities.json").read_text(encoding="utf8"))
ERRORS = (httpx.HTTPError, ValueError, KeyError, TypeError)


def event_nodes(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue
        nodes = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for node in nodes:
            if isinstance(node, dict) and node.get("@type") in ("Event", "MusicEvent", "TheaterEvent", "SportsEvent"):
                yield node


def make_event(platform, city, window, url, name, first, last, venue, price, image=None, kind=""):
    if not first or not name:
        return None
    first_day = date.fromisoformat(first[:10])
    last_day = date.fromisoformat((last or first)[:10])
    if first_day > last_day or first_day > window[1] or last_day < window[0]:
        return None
    period = str(first_day) if first_day == last_day else f"{first_day} 至 {last_day}"
    summary = " · ".join(filter(None, [city, kind, period, venue]))
    return Place(id=identity(platform, url), name=name[:120], category="活动", source=platform, url=url,
                 event_start=first_day, event_end=last_day, address=venue[:400], reason=summary[:600],
                 cost=price, image=image, evidence=[evidence(platform, "place", "live", url=url, text=summary)])


def structured_event(node, platform, city, window, url, kind=""):
    if node.get("eventStatus", "").endswith(("EventCancelled", "EventPostponed")):
        return None
    location = node.get("location") or {}
    offers = node.get("offers") or {}
    offers = offers[0] if isinstance(offers, list) and offers else offers
    price = offers.get("price", offers.get("lowPrice")) if isinstance(offers, dict) and offers.get("priceCurrency") == "CNY" else None
    image = node.get("image")
    if isinstance(image, list):
        image = next(iter(image), None)
    if isinstance(image, dict):
        image = image.get("url")
    return make_event(platform, city, window, url, node.get("name"), node.get("startDate"), node.get("endDate"),
                      location.get("name", "") if isinstance(location, dict) else "", price, image, kind)


def damai(city, window, period):
    places = []
    for node in event_nodes(page("https://www.damai.cn/")):
        link = node.get("url") or ""
        if urlsplit(link).hostname not in ("item.damai.cn", "www.damai.cn"):
            continue
        if city not in json.dumps(node.get("location"), ensure_ascii=False):
            continue
        item = structured_event(node, "大麦", city, window, link)
        if item:
            places.append(item)
    return places


@lru_cache(maxsize=4)
def huodong_cities(period):
    return {text(link):link["href"] for link in page("https://huodong.com/event").select("a.filter-option[href]")
            if re.fullmatch(r"/event/[a-z]+", link["href"])}


@lru_cache(maxsize=512)
def huodong_detail(url, period):
    return next(event_nodes(page(url)), {})


def huodong(city, window, period):
    path = huodong_cities(period).get(city)
    if not path:
        return []
    def read(entry):
        url, kind = entry
        try:
            return structured_event(huodong_detail(url, period), "活动网", city, window, url, kind)
        except ERRORS:
            return None
    places, seen = {}, set()
    with ThreadPoolExecutor(max_workers=3) as pool:
        for number in range(1, 7):
            suffix = "" if number == 1 else f"?page={number}"
            try:
                listing = page("https://huodong.com" + path + suffix)
            except ERRORS:
                if not places:
                    raise
                break
            entries = []
            for card in listing.select("article.activity-card"):
                link = card.select_one("a.card-hit[href]")
                location = text(card.select_one(".meta-location")).split("·")[0].strip().removesuffix("市")
                if location == city and link and re.fullmatch(r"/event/detail/[a-zA-Z0-9_-]+", link["href"]) and link["href"] not in seen:
                    seen.add(link["href"])
                    entries.append(("https://huodong.com" + link["href"], text(card.select_one(".tag"))))
            for item in pool.map(read, entries):
                if item:
                    places.setdefault((normalized(item.name), item.event_start, item.event_end), item)
                    if len(places) == 50:
                        return list(places.values())
            if not entries or not listing.find("a", href=f"{path}?page={number + 1}"):
                break
    return list(places.values())


def showstart(city, window, period):
    code = SHOWSTART_CITIES.get(city)
    if not code:
        return []
    places = {}
    for number in range(1, 4):
        url = f"https://www.showstart.com/event/list?pageNo={number}&pageSize=20&cityCode={code}"
        try:
            rows = showstart_page(city, window, url)
        except ERRORS:
            if not places:
                raise
            break
        for item in rows:
            places.setdefault(item.id, item)
            if len(places) == 50:
                return list(places.values())
    return list(places.values())


def showstart_page(city, window, url):
    places = []
    for card in page(url).select("a.show-item[href]"):
        venue = text(card.select_one(".addr"))
        if not venue.startswith(f"[{city}]") or not re.fullmatch(r"/event/\d+", card["href"]):
            continue
        dates = re.findall(r"\d{4}[-/]\d{2}[-/]\d{2}", text(card.select_one(".time")).replace("/", "-"))
        amount = re.search(r"[¥￥]\s*(\d+(?:\.\d+)?)", text(card.select_one(".price")))
        photo = card.select_one("img[data-src], img[src]")
        try:
            clock = re.search(r"\b\d{1,2}:\d{2}\b", text(card.select_one(".time")))
            item = make_event("秀动", city, window, urljoin(url,card["href"]), text(card.select_one(".title")),
                              dates[0] if dates else None, dates[-1] if dates else None, venue.split("]",1)[1],
                              amount[1] if amount else None, (photo.get("data-src") or photo.get("src")) if photo else None,
                              kind="开演 "+clock[0] if clock else "")
        except ERRORS:
            continue
        if item:
            places.append(item)
    return places


@lru_cache(maxsize=96)
def _discover(city, start, days, period):
    window = start, start + timedelta(days=days-1)
    places, statuses = {}, {}
    for name, loader in (("大麦", damai), ("活动网", huodong), ("秀动", showstart)):
        try:
            rows = loader(city, window, period)
        except ERRORS:
            statuses[name] = "暂时无法读取"
            continue
        statuses[name] = "已采集" if rows else "暂无可匹配活动"
        for row in rows:
            key = normalized(row.name), row.event_start, row.event_end
            places.setdefault(key, row)
        if len(places) >= 50:
            break
    return {"items": list(places.values())[:50], "status": statuses}


def entertainment(request, *, refresh=False):
    # An explicit refresh must also bypass nested provider/detail caches. Each
    # refresh gets its own key; unrelated cities' cached results are untouched.
    period = ("refresh", uuid4().hex) if refresh else int(monotonic()//900)
    return _discover(request.destination.strip().removesuffix("市"), request.start_date, request.days, period)
