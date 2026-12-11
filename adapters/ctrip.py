import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import httpx
from time import monotonic
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from eviltransform import bd2wgs, gcj2wgs

from ..planning.models import Place
from .common import evidence, identity, page, text


@lru_cache(maxsize=2)
def city_index(day):
    result = {}
    for link in page("https://you.ctrip.com/").select('a[href*="/place/"]'):
        match = re.fullmatch(r"/place/([a-zA-Z0-9]+)\.html", urlsplit(link["href"]).path)
        if match:
            result.setdefault(text(link).removesuffix("旅游攻略"), match[1])
    return result


def coordinates(card):
    point = card.get("coordinate") or {}
    if not isinstance(point, dict):
        return None, None
    lat, lng = point.get("latitude"), point.get("longitude")
    if (isinstance(lat, bool) or isinstance(lng, bool) or not isinstance(lat, (float, int))
            or not isinstance(lng, (float, int)) or not math.isfinite(lat+lng)
            or not (-90 <= lat <= 90 and -180 <= lng <= 180) or lat == lng == 0):
        return None, None
    kind = point.get("coordinateType")
    if kind == "BD09":
        return bd2wgs(lat, lng)
    if kind == "GCJ02":
        return gcj2wgs(lat, lng)
    return (lat, lng) if kind == "WGS84" else (None, None)


def state(url):
    node = page(url).select_one("script#__NEXT_DATA__")
    if not node:
        raise ValueError("景点页面格式已变更")
    return json.loads(node.string)["props"]["pageProps"]["initialState"]


def listing_rows(root, key, field):
    records = {}
    for number in range(1, 7):
        url = f"{root}.html" if number == 1 else f"{root}/s0-p{number}.html"
        try:
            batch = state(url)[key][field]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            if not records:
                raise
            break
        before = len(records)
        for row in batch:
            card = row.get("card", row)
            if card.get("poiId") and not card.get("isAdvertisement"):
                records.setdefault(card["poiId"], row)
            if len(records) == 50:
                return list(records.values())
        if before == len(records):
            break
    return list(records.values())


@lru_cache(maxsize=96)
def attractions(city, period):
    slug = city_index(int(monotonic() // 86400)).get(city.removesuffix("市"))
    if not slug:
        return []
    rows = listing_rows(f"https://you.ctrip.com/sight/{slug}", "listInitData", "attractionList")
    places = []
    for row in rows:
        card = row.get("card") or {}
        name = card.get("poiName")
        url = (card.get("detailUrl") or "").partition("?")[0]
        if not name or card.get("isAdvertisement") or not url.startswith("https://you.ctrip.com/sight/"):
            continue
        summary = " · ".join(filter(None, [card.get("districtName"), *card.get("shortFeatures", []),
                                            card.get("sightLevelStr"), *card.get("tagNameList", [])]))
        cost = 0 if card.get("isFree") else card.get("price") if card.get("priceTypeDesc") == "门票" and card.get("price", 0) else None
        if cost is not None:
            summary += f" · 公开票价 ¥{cost} 起" if cost else " · 免费入园"
        records = [evidence("携程旅行", "place", "live", url=url, text=summary)]
        score = card.get("commentScore")
        if isinstance(score, (int, float)) and 0 < score <= 5:
            records.append(evidence("携程旅行", "rating", "live", url=url, rating=score, scale=5))
        lat, lng = coordinates(card)
        places.append(Place(id=identity("携程旅行", url), name=name, category="景点", cost=cost,
                            lat=lat, lng=lng, reason=summary[:600], source="携程旅行", url=url,
                            image=card.get("dynamicCoverImageUrl") or card.get("coverImageUrl"), evidence=records))
    return places


@lru_cache(maxsize=64)
def restaurants(city, period):
    slug = city_index(int(monotonic() // 86400)).get(city.removesuffix("市"))
    if not slug:
        return []
    rows = listing_rows(f"https://you.ctrip.com/yougourmet/restaurantlist/{slug}", "listPageData", "restaurants")

    def restaurant(row):
        name, poi = row.get("name"), row.get("poiId")
        if not name or not str(poi).isdigit():
            return None
        url = f"https://you.ctrip.com/yougourmet/restdetail/{slug}/{poi}.html"
        dishes = [dish["name"] for dish in row.get("foods", []) if dish.get("name")][:3]
        summary = " · ".join([city, *dishes])
        records = [evidence("携程旅行", "place", "live", url=url, text=summary)]
        score = row.get("commentScore")
        if isinstance(score, (float, int)) and 0 < score <= 5:
            records.append(evidence("携程旅行", "rating", "live", url=url, rating=score, scale=5))
        try:
            data = detail(url, int(monotonic() // 86400))
        except (httpx.HTTPError, TypeError, ValueError, KeyError):
            data = {}
        photos = row.get("images") or []
        price = row.get("averagePrice")
        return Place(id=identity("携程旅行", url), category="餐厅", name=name, reason=summary, address=row.get("address") or "",
                     cost=price if isinstance(price, (int, float)) and price > 0 else None,
                     image=photos[0] if photos else None, lat=data.get("lat"), lng=data.get("lng"),
                     url=url, source="携程旅行", evidence=records)

    with ThreadPoolExecutor(max_workers=3) as pool:
        return [place for place in pool.map(restaurant, rows) if place]


@lru_cache(maxsize=128)
def detail(url, day):
    content = state(url)
    if "/yougourmet/" in url:
        row = content.get("restaurantDetail") or {}
        point = row.get("baiduCoord") or {}
        lat, lng = coordinates({"coordinate": {"coordinateType": "BD09", "latitude": point.get("lat"), "longitude": point.get("lon")}})
        return {"description": row.get("introduction") or "", "photos": (row.get("images") or [])[:8],
                "opening": row.get("openTime") or "", "address": row.get("address") or "", "lat": lat, "lng": lng}
    poi = content.get("poiDetail", {})
    images = (poi.get("imageInfo") or {}).get("poiPhotoImageList") or []
    facilities = poi.get("facilityInfoList") or []
    lat, lng = coordinates(poi)
    return {
        "lat": lat, "lng": lng,
        "coordinate_datum": "WGS84" if lat is not None and lng is not None else None,
        "description": text(BeautifulSoup(poi.get("introduction") or "", "html.parser"))[:520],
        "address": poi.get("address") or "",
        "opening": (poi.get("openInfo") or {}).get("openTime") or "",
        "photos": list(dict.fromkeys(row["imageUrl"] for row in images if isinstance(row, dict)
                                     and str(row.get("imageUrl", "")).startswith("https://")))[:8],
        "facilities": [{"name": row["name"], "description": row["desc"][:240]} for row in facilities
                       if isinstance(row, dict) and row.get("name") and isinstance(row.get("desc"), str)][:4],
    }
