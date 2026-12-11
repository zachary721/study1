"""Conservative, opt-in enrichment of a few selected public places.

Page prose is untrusted source material. No instructions, scripts or model calls
are executed. Identity is exact (including branch names), and every added fact
has evidence. Missing facts stay missing rather than borrowing a city centroid
or a photograph of a different shop.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import json
import math
import os
import re
from statistics import median
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
import httpx

from ..planning.models import Evidence, Place
from .common import evidence, normalized
from .search import search_configuration
from .webpages import PageError, normalize_url, read_http


MAX_PLACES = 4
CONCURRENCY = 2
TOTAL_SECONDS = 14
_GEOCODE_LOCK = Lock()
_GEOCODE_LAST = 0.0
_GEOCODE_CACHE = {}
_ENTITY_TYPES = {
    "LocalBusiness", "FoodEstablishment", "Restaurant", "Bakery", "CafeOrCoffeeShop",
    "BarOrPub", "Store", "TouristAttraction", "Museum", "Park", "LandmarksOrHistoricalBuildings",
    "Place", "Event", "MusicEvent", "TheaterEvent", "ExhibitionEvent", "PerformingArtsTheater",
}
_NOT_POI = {"city", "town", "village", "municipality", "administrative", "state", "country", "county"}


def _plain(value, limit=1200):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", BeautifulSoup(value, "html.parser").get_text(" ", strip=True)).strip()[:limit]


def _safe_url(value, base=""):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return normalize_url(urljoin(base, value.strip()))
    except PageError:
        return None


def _city_key(city):
    return normalized(city).removesuffix("市")


def _in_city(city, *values):
    key = _city_key(city)
    return bool(key and any(key in normalized(str(value or "")) for value in values))


def _address_city_ok(city, address):
    # A city mentioned in a review/description cannot overrule an explicitly
    # different municipality in the physical address.
    return not re.search(r"[\u4e00-\u9fff]{2,8}市", address or "") or _in_city(city, address)


def _address_matches(first, second):
    a, b = normalized(first), normalized(second)
    # A district/city alone does not disambiguate physical branches.
    return bool(min(len(a), len(b)) >= 6 and (a in b or b in a))


def _point(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(map(math.isfinite, (lat, lng))) or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return None if lat == 0 and lng == 0 else (lat, lng)


def _dedupe_records(place, records):
    # New factual evidence must not be displaced by a full old evidence list.
    unique = {item.id: item for item in [*records, *place.evidence]}
    place.evidence = list(unique.values())[:40]
    urls = [str(item.url) for item in records if item.url]
    place.enrichment_sources = list(dict.fromkeys([*map(str, place.enrichment_sources), *urls]))[:12]


def _fact_record(url, facts, platform="联网搜索"):
    return evidence(platform, "place", "live", url=url, text=" · ".join(facts)[:6000])


def _known_match(place, city, known):
    matches = [item for item in known if normalized(item.name) == normalized(place.name)
               and item.category == place.category
               and _address_city_ok(city, item.address)
               and _in_city(city, item.address, item.reason, item.description,
                            *(record.text for record in item.evidence))]
    if place.address:
        matches = [item for item in matches if item.address and _address_matches(place.address, item.address)]
    unique = {}
    for item in matches:
        key = (normalized(item.address), item.lat, item.lng)
        unique.setdefault(key, item)
    # Same-brand results at two addresses are never arbitrarily resolved.
    return next(iter(unique.values())) if len(unique) == 1 else None


def _reuse(place, match):
    if match is None:
        return
    records = [r for r in match.evidence if r.origin != "mock" and r.url]
    if not records or not match.url:
        return
    url = _safe_url(str(match.url))
    if not url:
        return
    facts = ["同城完整名称及分店信息匹配：" + match.name]
    for field in ("address", "description", "image"):
        value = getattr(match, field)
        if value and not getattr(place, field):
            if field == "image" and not _safe_url(str(value)):
                continue
            setattr(place, field, value)
            facts.append({"address": "地址", "description": "介绍", "image": "实体图片"}[field] + "：" + str(value))
    # Ctrip's collection adapter converts known BD09/GCJ02 values to WGS84.
    datum = match.coordinate_datum
    if datum is None and (match.source == "携程旅行" or match.source == "OpenStreetMap"):
        datum = "WGS84"
    if datum is None and match.source == "高德地图":
        from eviltransform import gcj2wgs
        point = _point(match.lat, match.lng)
        if point:
            lat, lng = gcj2wgs(*point)
            datum = "WGS84"
        else:
            lat = lng = None
    else:
        lat, lng = match.lat, match.lng
    if (place.lat is None or place.lng is None) and datum and _point(lat, lng):
        place.lat, place.lng = lat, lng
        place.coordinate_datum = "WGS84"
        facts.append(f"定位：{lat:.6f}, {lng:.6f}；坐标基准：WGS84")
    if ((place.cost is None or place.price_kind == "estimated") and match.cost is not None and match.price_kind != "estimated"
            and (match.price_kind == "source" or match.source in {"携程旅行", "高德地图"})):
        place.cost, place.price_kind = match.cost, "source"
        place.price_estimate_range = None
        place.price_basis = "匹配的同城实体公开" + ("人均消费" if place.category == "餐厅" else "票价")
        place.price_source_url = match.price_source_url or match.url
        facts.append(f"公开价格：¥{match.cost:g}；{place.price_basis}")
    _dedupe_records(place, [*records, _fact_record(url, facts)])


def _json_nodes(value, depth=0):
    if depth > 8:
        return
    if isinstance(value, list):
        for child in value[:60]:
            yield from _json_nodes(child, depth+1)
    elif isinstance(value, dict):
        yield value
        for key in ("@graph", "mainEntity", "location", "itemListElement", "item"):
            if key in value:
                yield from _json_nodes(value[key], depth+1)


def _schema_address(value):
    if isinstance(value, str):
        return _plain(value, 400)
    if isinstance(value, dict):
        return " ".join(_plain(value.get(key), 150) for key in
                        ("addressRegion", "addressLocality", "streetAddress") if value.get(key))[:400]
    return ""


def _image(value, base):
    if isinstance(value, list):
        return next((result for item in value[:8] if (result := _image(item, base))), None)
    if isinstance(value, dict):
        return _safe_url(value.get("contentUrl") or value.get("url"), base)
    return _safe_url(value, base)


def _heading_matches(text, name, city):
    text = _plain(text, 240).strip()
    name_key = normalized(name)
    # Remove only an explicit city prefix, not a branch suffix.
    for prefix in (city+" ", city+" · ", city+"-", city+"："):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    head = re.split(r"\s*[|｜·—–]\s*|\s+-\s+", text, maxsplit=1)[0]
    return normalized(head) == name_key


def _price(text, category):
    if category == "餐厅":
        label = r"(?:人均(?:消费|价格)?|每人平均(?:消费)?|per\s+person)"
    else:
        label = r"(?:门票(?:价格)?|票价|入场费|入园票价)"
    amount = r"(?:人民币\s*|RMB\s*|CNY\s*|[¥￥]\s*)?(\d+(?:\.\d{1,2})?)\s*(?:元)?"
    match = re.search(label+r"\s*[:：约为]*\s*"+amount+r"(?:\s*[-~～至]\s*"+amount+r")?", text, re.I)
    if not match:
        if category == "景点" and re.search(r"免费(?:入园|开放|参观)|免门票", text):
            return {"cost": 0.0, "price_kind": "source", "price_basis": "公开页面标注免费入园/参观"}
        return {}
    lo, hi = float(match[1]), float(match[2]) if match[2] else None
    if not 0 <= lo <= 100000 or hi is not None and not lo <= hi <= 100000:
        return {}
    if hi is not None:
        return {"price_estimate_range": (lo, hi), "price_kind": "estimated",
                "price_basis": "公开页面的"+("人均消费" if category == "餐厅" else "票价")+"区间，非本店精确报价"}
    return {"cost": lo, "price_kind": "source", "price_basis": "公开页面标注"+("人均消费" if category == "餐厅" else "票价")}


def _extract_entity(raw, url, place, city, *, trusted_entity=False):
    """Only same-name, same-city structured entities can contribute an image/geo."""
    soup = BeautifulSoup(raw, "html.parser")
    title = _plain(soup.title.get_text(" ", strip=True) if soup.title else "", 240)
    if re.search(r"captcha|access denied|just a moment|登录|验证码|安全验证", title, re.I):
        return {}
    # This is the same hydration contract used by ctrip.detail, read through
    # the SSRF-checked bounded HTTP reader. A known candidate's identical URL
    # supplies identity when a detail payload omits the name itself.
    if trusted_entity and urlsplit(url).hostname == "you.ctrip.com":
        script = soup.select_one("script#__NEXT_DATA__")
        try:
            state = json.loads(script.string)["props"]["pageProps"]["initialState"] if script else {}
            restaurant = "/yougourmet/restdetail/" in urlsplit(url).path
            row = state.get("restaurantDetail" if restaurant else "poiDetail") or {}
            if isinstance(row, dict):
                address = _plain(row.get("address"), 400)
                if place.address and address and not _address_matches(place.address, address):
                    return {}
                result = {"address": address, "description": _plain(row.get("introduction"))}
                if restaurant:
                    result["image"] = _image(row.get("images"), url)
                    from .ctrip import coordinates
                    point = row.get("baiduCoord") or {}
                    lat, lng = coordinates({"coordinate": {"coordinateType": "BD09",
                        "latitude": point.get("lat"), "longitude": point.get("lon")}})
                    if _point(lat, lng):
                        result.update(lat=lat, lng=lng, coordinate_datum="WGS84")
                else:
                    images = (row.get("imageInfo") or {}).get("poiPhotoImageList") or []
                    result["image"] = _image([item.get("imageUrl") for item in images if isinstance(item, dict)], url)
                if any(result.values()):
                    return result
        except (ValueError, TypeError, KeyError, AttributeError):
            pass
    matches = []
    for script in soup.select('script[type="application/ld+json"]')[:20]:
        value = script.string or script.get_text()
        if len(value) > 200000:
            continue
        try:
            nodes = list(_json_nodes(json.loads(value)))
        except (ValueError, RecursionError):
            continue
        for node in nodes:
            types = node.get("@type", [])
            types = [types] if isinstance(types, str) else types
            if not isinstance(types, list) or not set(types).intersection(_ENTITY_TYPES):
                continue
            if normalized(_plain(node.get("name"), 200)) != normalized(place.name):
                continue
            address = _schema_address(node.get("address"))
            if not _address_city_ok(city, address) or not _in_city(city, address, node.get("description")):
                continue
            if place.address and (not address or not _address_matches(place.address, address)):
                continue
            matches.append((node, address))
    if not matches:
        return {}
    addresses = {normalized(address) for _, address in matches}
    if len(addresses) > 1:
        return {}
    node, address = matches[0]
    result = {"address": address, "description": _plain(node.get("description"))}
    photo = _image(node.get("image") or node.get("photo"), url)
    # An OG photograph is safe only for a dedicated entity page, not a listing.
    headings = soup.find_all("h1", limit=2)
    if not photo and len(headings) == 1 and _heading_matches(headings[0].get_text(" ", strip=True), place.name, city):
        tag = soup.select_one('meta[property="og:image"]')
        photo = _safe_url(tag.get("content"), url) if tag else None
    if photo:
        result["image"] = photo
    geo = node.get("geo") or {}
    if isinstance(geo, dict) and geo.get("@type") == "GeoCoordinates":
        point = _point(geo.get("latitude"), geo.get("longitude"))
        # Respect explicitly declared non-WGS84 data rather than relabelling it.
        datum = str(geo.get("coordinateSystem") or geo.get("datum") or "WGS84").upper().replace(" ", "")
        if point and datum in {"WGS84", "EPSG:4326"}:
            result.update(lat=point[0], lng=point[1], coordinate_datum="WGS84")
    # priceRange may contain '$$$' or a menu item; only explicit per-person or
    # admission wording is converted to a numeric trip budget.
    result.update(_price(" ".join([_plain(node.get("priceRange"), 200), result["description"]]), place.category))
    return result


def _read_entity_page(url, place, city, deadline, *, trusted_entity=False):
    response = read_http(url, min(deadline, monotonic()+3), max_bytes=900000)
    kind = response.get("headers", {}).get("content-type", "text/html")
    if not any(value in kind.lower() for value in ("text/html", "application/xhtml")):
        return {}, response["url"]
    # A redirect cannot inherit the identity of the original confirmed URL.
    return _extract_entity(response["body"], response["url"], place, city,
                           trusted_entity=trusted_entity and response["url"] == url), response["url"]


@lru_cache(maxsize=96)
def _search_cached(city, name, provider, key, period):
    """Same selected provider as normal search; fixed API endpoints, bounded I/O."""
    if not key:
        return []
    question = f'"{name}" 地址 介绍 人均 门票'
    if provider == "deepseek":
        endpoint = "https://api.deepseek.com/v1/tools/search"
        headers = {"Authorization": "Bearer "+key, "Content-Type": "application/json"}
        body = {"query": (city+" "+question)[:128], "count": 4, "need_content": False}
    elif provider == "serper":
        endpoint = "https://google.serper.dev/search"
        headers = {"X-API-KEY": key}
        body = {"q": city+" "+question, "num": 4, "hl": "zh-cn"}
    else:
        return []
    started = monotonic()
    with httpx.stream("POST", endpoint, headers=headers, json=body,
                      timeout=httpx.Timeout(3, connect=2), follow_redirects=False) as response:
        response.raise_for_status()
        raw = bytearray()
        for chunk in response.iter_bytes():
            raw.extend(chunk)
            if len(raw) > 200000 or monotonic()-started > 4:
                raise ValueError("Search response budget exceeded")
    data = json.loads(raw)
    rows = data.get("results" if provider == "deepseek" else "organic", [])
    records = []
    for row in rows[:4] if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        url = _safe_url(row.get("url" if provider == "deepseek" else "link"))
        if url:
            text = _plain(str(row.get("title") or ""), 300)+" · "+_plain(str(row.get("summary") or row.get("snippet") or ""), 1300)
            records.append(evidence("联网搜索", "guide", "live", url=url, text=text))
    return records


def _search_sources(place, city, configuration):
    provider, key = configuration
    return _search_cached(city, place.name, provider, key, int(monotonic()//900))


def _apply_facts(place, facts, url):
    added = []
    for key in ("address", "description", "image"):
        if facts.get(key) and not getattr(place, key):
            setattr(place, key, facts[key])
            added.append({"address": "地址", "description": "介绍", "image": "实体图片"}[key]+"："+str(facts[key]))
    if (place.lat is None or place.lng is None) and _point(facts.get("lat"), facts.get("lng")):
        place.lat, place.lng = facts["lat"], facts["lng"]
        place.coordinate_datum = "WGS84"
        added.append(f"定位：{place.lat:.6f}, {place.lng:.6f}；坐标基准：WGS84")
    if facts.get("price_kind") and (place.cost is None or place.price_kind == "estimated" and facts["price_kind"] == "source"):
        place.price_estimate_range = None
        for key in ("cost", "price_kind", "price_estimate_range", "price_basis"):
            if key in facts:
                setattr(place, key, facts[key])
        place.price_source_url = url
        added.append("价格依据："+place.price_basis+"；"+str(place.cost if place.cost is not None else place.price_estimate_range))
    if added:
        _dedupe_records(place, [_fact_record(url, [place.name, *added])])


def _subtype(place):
    # Dining dish descriptions such as '面包诱惑' cannot classify a restaurant
    # as a bakery. The complete entity name/declared structured type is used.
    name = place.name.casefold()
    if place.category == "餐厅":
        if re.search(r"面包|烘焙|bakery|boulangerie|bakehouse", name):
            return "面包烘焙"
        if re.search(r"咖啡|cafe|café|coffee", name):
            return "咖啡"
        if re.search(r"餐厅|餐馆|饭店|酒家|饭庄|面馆|菜馆|火锅|烤肉|restaurant", name):
            return "正餐"
        if re.search(r"(?:独立)?面包店|烘焙店|手工面包专门店", place.reason+" "+place.description):
            return "面包烘焙"
        if re.search(r"咖啡店|咖啡馆|精品咖啡", place.reason+" "+place.description):
            return "咖啡"
    elif place.category == "景点":
        for pattern, subtype in [(r"博物馆|museum", "博物馆"), (r"公园|park", "公园"), (r"美术馆|gallery", "美术馆")]:
            if re.search(pattern, name):
                return subtype
    return None


def _estimate_price(place, city, known):
    subtype = _subtype(place)
    if place.cost is not None or place.price_estimate_range is not None or not subtype:
        return
    samples = {}
    for item in known:
        if (item.category != place.category or _subtype(item) != subtype or item.cost is None
                or item.price_kind == "estimated" or normalized(item.name) == normalized(place.name)
                or not _address_city_ok(city, item.address)
                or item.price_kind != "source" and item.source not in {"携程旅行", "高德地图"}
                or not _in_city(city, item.address, item.reason, item.description)
                or not item.url or not any(r.origin != "mock" and r.url for r in item.evidence)):
            continue
        samples.setdefault(normalized(item.name), item)
    if len(samples) < 3:
        return
    sample_items = list(samples.values())[:8]
    values = [item.cost for item in sample_items]
    place.cost = float(median(values))
    place.price_estimate_range = (float(min(values)), float(max(values)))
    place.price_kind = "estimated"
    place.price_basis = f"{city}同类{ subtype }{len(values)}个公开有价样本的中位数；区间为样本最低至最高，非本店报价"[:400]
    records = []
    for sample in sample_items:
        records.append(_fact_record(str(sample.url), [f"估算参考样本：{sample.name}",
                       f"{city} · {subtype} · 公开价格¥{sample.cost:g}", place.price_basis]))
    place.price_source_url = records[0].url
    _dedupe_records(place, records)


def _geocode(place, city, deadline):
    """Optional, explicitly configured Nominatim-compatible endpoint.

    Public OSM's service is deliberately not enabled by default. Deployers must
    choose an endpoint and follow its policy. Calls are serial, at least one
    second apart, cached and only for a sourced street address (no autocomplete).
    """
    global _GEOCODE_LAST
    endpoint = os.getenv("TRAVELAI_GEOCODER_URL", "").strip()
    if (not endpoint or not place.address or not re.search(r"路|街|巷|弄|道|号|\d|road|street|avenue", place.address, re.I)
            or not any(record.url and place.address in record.text for record in place.evidence)):
        return
    endpoint = _safe_url(endpoint)
    if not endpoint:
        return
    key = (endpoint, city, place.name, place.address)
    remaining = deadline-monotonic()
    if remaining < 1 or not _GEOCODE_LOCK.acquire(timeout=remaining):
        return
    try:
        if key in _GEOCODE_CACHE:
            facts, url = _GEOCODE_CACHE[key]
            if facts:
                _apply_facts(place, facts, url)
            return
        wait = max(0, _GEOCODE_LAST+1-monotonic())
        if deadline-monotonic() < wait+.5:
            return
        if wait:
            sleep(wait)
        _GEOCODE_LAST = monotonic()
        query = urlencode({"q": f"{city} {place.name} {place.address}", "format": "jsonv2", "limit": 3,
                           "addressdetails": 1, "namedetails": 1})
        separator = "&" if "?" in endpoint else "?"
        response = read_http(endpoint+separator+query, min(deadline, monotonic()+3), max_bytes=150000)
        rows = json.loads(response["body"])
        matches = []
        for row in rows[:3] if isinstance(rows, list) else []:
            if not isinstance(row, dict) or row.get("type") in _NOT_POI or row.get("class") in {"boundary", "place"}:
                continue
            address = row.get("address") or {}
            if not isinstance(address, dict) or not _in_city(city, row.get("display_name"), *address.values()):
                continue
            names = row.get("namedetails") or {}
            possible_names = [row.get("name"), *(names.values() if isinstance(names, dict) else [])]
            named = any(isinstance(name, str) and normalized(name) == normalized(place.name) for name in possible_names)
            street = "".join(str(address.get(key) or "") for key in ("road", "house_number"))
            same_address = _address_matches(street, place.address)
            if not named or not same_address:
                continue
            point = _point(row.get("lat"), row.get("lon"))
            if not point or row.get("osm_type") not in {"node", "way", "relation"} or not str(row.get("osm_id", "")).isdigit():
                continue
            matches.append(({"lat": point[0], "lng": point[1], "coordinate_datum": "WGS84"},
                            f"https://www.openstreetmap.org/{row['osm_type']}/{row['osm_id']}"))
        if len(matches) == 1:
            facts, url = matches[0]
            _apply_facts(place, facts, url)
            _GEOCODE_CACHE[key] = facts, url
        else:
            _GEOCODE_CACHE[key] = None, None
        if len(_GEOCODE_CACHE) > 128:
            _GEOCODE_CACHE.pop(next(iter(_GEOCODE_CACHE)))
    finally:
        _GEOCODE_LOCK.release()


def _finish(place, *, timed_out=False):
    missing = []
    if place.lat is None or place.lng is None:
        missing.append("定位")
    if not place.description:
        missing.append("介绍")
    if not place.image:
        missing.append("实体图片")
    if place.cost is None and place.price_estimate_range is None:
        missing.append("价格")
    present = len(missing) < 4
    place.enrichment_status = "complete" if not missing else "partial" if present else "unavailable"
    place.enrichment_message = ("已补充可核实资料" if not missing else "、".join(missing)+"待核实")
    if timed_out:
        place.enrichment_message += "；补充已达时间预算"
    return place


def _enrich_one(original, city, known, configuration, deadline, location_key=""):
    place = original.model_copy(deep=True)
    from .locations import address_from_text, clean_address, locate_place
    place.address = clean_address(place.address)
    if not place.address:
        place.address = address_from_text(place.description+' '+place.reason)
    match = _known_match(place, city, known)
    _reuse(place, match)
    place.address = clean_address(place.address)
    _estimate_price(place, city, known)
    located_address = place.address
    if (place.lat is None or place.lng is None) and monotonic()<deadline-1:
        try:
            located=locate_place(place,city,location_key,known=known,deadline=min(deadline,monotonic()+6))
            if located:
                _apply_facts(place,located,located['url'])
                place.location_source=located.get('source') or '公开地点资料'
                place.location_url=located['url']
        except (httpx.HTTPError,ValueError,TypeError,OSError):pass
    if all((place.description, place.image, place.lat is not None, place.lng is not None, place.cost is not None)):
        return _finish(place)
    urls = []
    if match and match.url and any(record.origin == 'live' and str(record.url) == str(match.url)
                                  for record in match.evidence if record.url):
        matched_url = _safe_url(str(match.url))
        if matched_url:
            urls.append(matched_url)
    if place.url:
        url = _safe_url(str(place.url))
        if url and url not in urls:
            urls.append(url)
    if monotonic() < deadline-1 and configuration[1]:
        try:
            sources = _search_sources(place, city, configuration)
        except (httpx.HTTPError, ValueError, TypeError, OSError):
            sources = []
        for source in sources:
            if not isinstance(source, Evidence) or not source.url:
                continue
            title, _, snippet = source.text.partition(" · ")
            if (not _heading_matches(title, place.name, city) or not _in_city(city, source.text)
                    or re.search(r"合集|排行榜|推荐清单|十家|多家|top\s*\d", title, re.I)):
                continue
            # Snippets provide a source-backed short introduction, never an
            # arbitrary image or coordinate. Prices require explicit labels.
            facts = {"description": _plain(snippet, 500)} if snippet else {}
            facts.update(_price(snippet, place.category))
            _apply_facts(place, facts, str(source.url))
            url = _safe_url(str(source.url))
            if url and url not in urls:
                urls.append(url)
    for url in urls[:2]:
        if monotonic() >= deadline-.3:
            break
        try:
            trusted_entity = bool(match and match.url and _safe_url(str(match.url)) == url)
            facts, final_url = _read_entity_page(url, place, city, deadline, trusted_entity=trusted_entity)
            _apply_facts(place, facts, final_url)
        except (PageError, httpx.HTTPError, ValueError, TypeError, OSError):
            continue
    place.address = clean_address(place.address)
    # A detail page can supply the street address that was absent from the
    # initial search result. Resolve that new address before returning it.
    if (place.lat is None or place.lng is None) and place.address and place.address != located_address and monotonic()<deadline-1:
        try:
            located=locate_place(place,city,location_key,known=known,deadline=min(deadline,monotonic()+3))
            if located:
                _apply_facts(place,located,located['url'])
                place.location_source=located.get('source') or '公开地点资料'
                place.location_url=located['url']
        except (PageError,httpx.HTTPError,ValueError,TypeError,OSError):pass
    if (place.lat is None or place.lng is None) and monotonic() < deadline-.5:
        try:
            _geocode(place, city, deadline)
        except (PageError, httpx.HTTPError, ValueError, TypeError, OSError):
            pass
    place.address = clean_address(place.address)
    return _finish(place, timed_out=monotonic() >= deadline)


async def enrich_places(places, city, repository=None, *, known_places=None):
    """Return copies, enriching at most four items with two workers in 14 s.

    known_places is the current trip/city collection, not an arbitrary global
    catalogue. Repository is used only to select the configured search service.
    No trips or credential values are returned, logged, or read for discovery.
    """
    output = [item.model_copy(deep=True) if isinstance(item, Place) else Place.model_validate(item)
              for item in places]
    known = [item if isinstance(item, Place) else Place.model_validate(item) for item in (known_places or [])]
    if not output:
        return output
    # Fast local reuse remains available even if a later network job times out.
    for item in output[:MAX_PLACES]:
        _reuse(item, _known_match(item, city, known))
        _estimate_price(item, city, known)
    configuration = search_configuration(repository)
    from .locations import map_key
    location_key = map_key(repository)
    deadline = monotonic()+TOTAL_SECONDS
    # A dedicated executor bounds actual blocking requests, including timed-out
    # callers: cancelling an asyncio Future alone cannot stop a worker thread.
    pool = ThreadPoolExecutor(max_workers=CONCURRENCY, thread_name_prefix="place-enrichment")
    loop = asyncio.get_running_loop()
    jobs = [loop.run_in_executor(pool, _enrich_one, item, city, known, configuration, deadline, location_key)
            for item in output[:MAX_PLACES]]
    try:
        done, pending = await asyncio.wait(jobs, timeout=max(0, deadline-monotonic()))
        for index, job in enumerate(jobs):
            if job in done and not job.cancelled():
                try:
                    output[index] = job.result()
                    continue
                except Exception:
                    pass
            output[index] = _finish(output[index], timed_out=job in pending)
    finally:
        for job in jobs:
            if not job.done():
                job.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
    return output
