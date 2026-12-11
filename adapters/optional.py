"""Inactive Amap, Dianping and Xiaohongshu integration adapters."""

import json
import os
from collections import OrderedDict
from time import monotonic
from typing import Protocol
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from pydantic import ValidationError

from ..planning.models import Place, TripRequest
from .common import evidence, identity


class AuthorizedProvider(Protocol):
    async def search(self, request: TripRequest, keywords: list[str]) -> list[Place]:
        """Return normalized records with authorized provenance."""


class TTLCache:
    def __init__(self, ttl=900, capacity=128):
        self.values = OrderedDict()
        self.ttl = ttl
        self.capacity = capacity

    async def load(self, key, loader):
        saved = self.values.get(key)
        if saved and saved[0] > monotonic():
            self.values.move_to_end(key)
            return [item.model_copy(deep=True) for item in saved[1]]
        records = await loader()
        self.values[key] = (monotonic() + (self.ttl if records else 60), records)
        self.values.move_to_end(key)
        if len(self.values) > self.capacity:
            self.values.popitem(last=False)
        return [item.model_copy(deep=True) for item in records]


class PublicAdapter:
    provider: AuthorizedProvider | None = None

    def validate_url(self, url):
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.hostname not in self.domains or parts.port not in (None, 443)
                or parts.username is not None or parts.password is not None):
            raise ValueError(f"请输入{self.platform}的 HTTPS 链接。")
        return parts

    async def authorized_search(self, request, keywords):
        return await self.provider.search(request, keywords) if self.provider else []

    async def fetch(self, client, url):
        headers = {"User-Agent": "TravelAI/1.0"}
        for _ in range(3):
            parts = self.validate_url(url)
            robots_url = f"https://{parts.hostname}/robots.txt"
            rules_response = await client.get(robots_url, headers=headers, follow_redirects=False)
            if rules_response.status_code == 200:
                rules = RobotFileParser()
                rules.parse(rules_response.text.splitlines())
                if not rules.can_fetch("TravelAI", url):
                    return []
            elif rules_response.status_code not in (404, 410):
                return []
            async with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
                if response.is_redirect and response.headers.get("location"):
                    url = urljoin(url, response.headers["location"])
                    continue
                if response.status_code != 200 or "html" not in response.headers.get("content-type", ""):
                    return []
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > 1_500_000:
                        return []
                return self.parse(bytes(chunks), url)
        return []

    def parse(self, html, url):
        soup = BeautifulSoup(html, "html.parser")
        categories = {"TouristAttraction": "景点", "Restaurant": "餐厅", "TouristTrip": "活动",
                      "LocalBusiness": "餐厅", "FoodEstablishment": "餐厅"}
        records = []
        for script in soup.find_all("script", type="application/ld+json", limit=12):
            try:
                document = json.loads(script.string or "")
            except (ValueError, RecursionError):
                continue
            records.extend(document if isinstance(document, list) else [document])
        expanded = []
        for record in records[:50]:
            if isinstance(record, dict):
                expanded.append(record)
                if isinstance(record.get("@graph"), list):
                    expanded.extend(record["@graph"][:20])
        for node in soup.select('[itemtype$="/TouristAttraction"], [itemtype$="/Restaurant"], [itemtype$="/TouristTrip"]')[:12]:
            def field(name):
                tag = node.select_one(f'[itemprop="{name}"]')
                return (tag.get("content") or tag.get_text(" ", strip=True)) if tag else ""
            expanded.append({"@type": node["itemtype"].rsplit("/", 1)[-1],
                             "name": field("name"), "address": field("address"),
                             "description": field("description"), "review": {"reviewBody": field("reviewBody")}})
        places = []
        for p in expanded[:60]:
            if not isinstance(p, dict):
                continue
            types = p.get("@type", [])
            types = types if isinstance(types, list) else [types]
            category = next((categories[t] for t in types if isinstance(t, str) and t in categories), None)
            name = p.get("name")
            if not category or not isinstance(name, str) or not name.strip():
                continue
            address = p.get("address") or ""
            if isinstance(address, dict):
                address = " ".join(str(address.get(key) or "") for key in ("addressLocality", "streetAddress")).strip()
            details = str(p.get("description") or "")[:600]
            records = [evidence(self.platform, "place", "live", url=url, text=details)]
            rating = p.get("aggregateRating")
            if isinstance(rating, dict):
                try:
                    scale = float(rating.get("bestRating", 5))
                    score = float(rating["ratingValue"])
                    if 0 <= score <= scale and 0 < scale <= 100:
                        records.append(evidence(self.platform, "rating", "live", url=url, rating=score, scale=scale))
                except (KeyError, ValueError, TypeError):
                    pass
            reviews = p.get("review")
            for review in (reviews if isinstance(reviews, list) else [reviews])[:5]:
                if isinstance(review, dict) and isinstance(review.get("reviewBody"), str) and review["reviewBody"].strip():
                    records.append(evidence(self.platform, "review", "live", url=url, text=review["reviewBody"][:2000]))
            try:
                places.append(Place(name=name, category=category, address=str(address)[:400], url=url,
                                    source=self.platform, reason=details or "公开页面结构化地点资料", evidence=records))
            except ValidationError:
                continue
        return places


def amap_key():
    from ..repository import SQLiteTrips
    return os.getenv("AMAP_WEB_KEY") or SQLiteTrips().setting("amap_web_key") or ""


async def amap(client, endpoint, **params):
    key = amap_key()
    if not key:
        return {}
    response = await client.get("https://restapi.amap.com" + endpoint, params={**params, "key": key})
    response.raise_for_status()
    data = response.json()
    if data.get("status") != "1":
        code = str(data.get("infocode", ""))
        messages = {"10001": "高德 Web 服务 Key 无效", "10003": "高德 API 配额已用完",
                    "10006": "高德 Key 未获当前服务权限", "10009": "高德 Key 与平台类型不匹配"}
        raise ValueError(messages.get(code, "高德服务未返回有效数据，请检查密钥和额度"))
    return data


class AmapAdapter:
    platform = "高德地图"

    def __init__(self):
        self.cache = TTLCache()

    async def search(self, client, city, keyword, category, limit=6):
        key = amap_key()
        if not key:
            return []
        cache_key = identity(key, city, keyword, category, limit)

        async def load():
            params = {"city": city, "citylimit": "true", "keywords": keyword,
                      "offset": limit, "page": 1, "extensions": "all"}
            types = {"景点": "110000", "餐厅": "050000"}
            if category in types:
                params["types"] = types[category]
            results = await amap(client, "/v3/place/text", **params)
            places = []
            for poi in results.get("pois", []):
                try:
                    place = self.parse(poi, city, category)
                    if place:
                        places.append(place)
                except (ValidationError, ValueError, TypeError, KeyError, AttributeError):
                    continue
            return places

        return await self.cache.load(cache_key, load)

    def parse(self, poi, city, category):
        identifier = poi.get("id")
        location = poi.get("location")
        if not identifier or not isinstance(location, str) or not location:
            return None
        lng, lat = map(float, location.split(","))
        url = "https://uri.amap.com/marker?" + urlencode({"position": location, "name": poi["name"], "src": "TravelAI", "coordinate": "gaode"})
        meta = poi.get("biz_ext")
        meta = meta if isinstance(meta, dict) else {}
        address = poi.get("address")
        address = address if isinstance(address, str) else ""
        records = [evidence(self.platform, "place", "live", url=url, text=address)]
        try:
            score = float(meta.get("rating"))
            if 0 < score <= 5:
                records.append(evidence(self.platform, "rating", "live", url=url, rating=score, scale=5))
        except (ValueError, TypeError):
            pass
        try:
            cost = float(meta.get("cost"))
            cost = cost if 0 <= cost <= 100_000 else None
        except (ValueError, TypeError):
            cost = None
        return Place(id=identity(self.platform, identifier), name=poi["name"], category=category,
                     lng=lng, lat=lat, address=address, cost=cost, url=url,
                     source=self.platform, reason="高德地图收录地点",
                     minutes={"景点": 100, "餐厅": 60, "活动": 80}[category], evidence=records)


amap_adapter = AmapAdapter()
poi_search = amap_adapter.search


class DianpingAdapter(PublicAdapter):
    platform = "大众点评"
    domains = {"www.dianping.com", "dianping.com", "m.dianping.com"}

    def keywords(self, request):
        return [f"{request.destination} 特色餐厅", f"{request.destination} 商家评价"]


class XiaohongshuAdapter(PublicAdapter):
    platform = "小红书"
    domains = {"www.xiaohongshu.com", "xiaohongshu.com", "xhslink.com", "www.xhslink.com"}

    def keywords(self, request):
        return [f"{request.destination} {preference} 攻略" for preference in request.preferences] or [f"{request.destination} 旅行攻略"]
