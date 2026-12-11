"""Public page fetching and normalized evidence shared by travel sources."""

import hashlib
import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from time import monotonic
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from ..planning.models import Evidence


HOSTS = {"you.ctrip.com", "www.ctnews.com.cn", "www.weather.com.cn", "forecast.weather.com.cn",
         "www.damai.cn", "huodong.com", "www.showstart.com"}
AGENT = "TravelAI/1.0"


@lru_cache(maxsize=16)
def permissions(host, hour):
    response = httpx.get(f"https://{host}/robots.txt", timeout=5, headers={"User-Agent": AGENT})
    if response.status_code not in (404, 410):
        response.raise_for_status()
    rules = RobotFileParser()
    rules.parse(response.text.splitlines() if response.status_code == 200 else [])
    return rules


def public_bytes(url):
    parts = urlsplit(url)
    showstart_query = (parts.netloc == "www.showstart.com" and parts.path == "/event/list" and
                       re.fullmatch(r"pageNo=[1-3]&pageSize=20&cityCode=\d+", parts.query))
    huodong_query = (parts.netloc == "huodong.com" and re.fullmatch(r"/event/[a-z]+", parts.path) and
                     re.fullmatch(r"page=[2-6]", parts.query))
    if parts.scheme != "https" or parts.netloc not in HOSTS or (parts.query and not (showstart_query or huodong_query)):
        raise ValueError("来源网址无效")
    if not permissions(parts.netloc, int(monotonic() // 3600)).can_fetch(AGENT, url):
        raise ValueError("来源限制访问")
    with httpx.stream("GET", url, timeout=7, headers={"User-Agent": AGENT}) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > 5_000_000:
                raise ValueError("页面超出大小限制")
    return bytes(data)


def page(url):
    return BeautifulSoup(public_bytes(url), "html.parser")


def text(node):
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip() if node else ""


def identity(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()[:32]


def normalized(value):
    return re.sub(r"[\W_]+", "", value.casefold())


def evidence(platform, kind, origin, *, url=None, text="", rating=None, scale=None):
    return Evidence(id=identity(platform, kind, origin, url, text, rating, scale), platform=platform,
                    kind=kind, origin=origin, collected_at=datetime.now(timezone.utc), url=url,
                    text=text, rating=rating, rating_scale=scale)
