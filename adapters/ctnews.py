import asyncio
import re
from functools import lru_cache
from time import monotonic
from urllib.parse import urljoin

import httpx

from .common import AGENT, page, permissions, text


@lru_cache(maxsize=12)
def section(path, period):
    base = "https://www.ctnews.com.cn/" + path
    soup = page(base)
    articles = {}
    for link in soup.select('a[href*="/content/"]'):
        url = urljoin(base, link["href"]).replace("http://", "https://", 1)
        date = re.fullmatch(r"https://www\.ctnews\.com\.cn/[\w/]+/content/(\d{4}-\d{2})/(\d{2})/content_\d+\.html", url)
        if not date:
            continue
        article = articles.setdefault(url, {"url": url, "date": "-".join(date.groups()), "title": "", "image": "", "summary": ""})
        title = text(link)
        if len(title) >= 6 and not article["title"]:
            article["title"] = title
            parent = link.find_parent("li")
            if parent:
                article["summary"] = text(parent.select_one('[class*="summary"]')).replace("【详情】", "")[:140]
        img = link.select_one("img[src]")
        if img:
            article["image"] = urljoin(base, img["src"]).replace("http://", "https://", 1)
    return [item for item in articles.values() if item["title"]]


@lru_cache(maxsize=96)
def search_titles(city, period):
    host = "www.ctnews.com.cn:8088"
    url = f"https://{host}/xy/Search.do"
    if not permissions(host, int(monotonic() // 3600)).can_fetch(AGENT, url):
        return []
    response = httpx.post(url, headers={"User-Agent": AGENT}, timeout=6,
                          data={"title": city, "q": "", "pageNo": 1, "pageSize": 8,
                                "siteID": 1, "channel": 1, "sort": "date desc"})
    response.raise_for_status()
    articles = []
    for row in response.json().get("article") or []:
        link = str(row.get("url", "")).replace("http://", "https://", 1)
        if city in (row.get("title") or "") and link.startswith("https://www.ctnews.com.cn/"):
            articles.append({"url": link, "title": row["title"], "date": row.get("date", ""),
                             "image": "", "summary": (row.get("Abstract") or "")[:140]})
    return articles


@lru_cache(maxsize=128)
def article_image(url):
    node = page(url).select_one('.content img[src], article img[src], meta[property="og:image"]')
    if node:
        image = urljoin(url, node.get("src") or node.get("content", "")).replace("http://", "https://", 1)
        if image.startswith("https://"):
            return image
    return ""


async def with_images(items, enabled):
    rows = [dict(item) for item in items[:6]]
    if enabled:
        missing = [row for row in rows if not row["image"]]
        images = await asyncio.gather(*(asyncio.to_thread(article_image, row["url"]) for row in missing), return_exceptions=True)
        for row, image in zip(missing, images):
            if isinstance(image, str):
                row["image"] = image
    return rows


async def news(city, images=False):
    city = city.strip().removesuffix("市")
    if not city:
        return {"items": [], "available": True}
    try:
        matches = await asyncio.to_thread(search_titles, city, int(monotonic() // 1800))
        if matches:
            return {"items": await with_images(matches, images), "available": True}
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        pass
    paths = ["dongtai/node_1824.html", "wenhua/node_1827.html", "chanye/node_1825.html", "dongtai/node_1824_2.html", "wenhua/node_1827_2.html", ""]
    batches = await asyncio.gather(*(asyncio.to_thread(section, path, int(monotonic() // 1800)) for path in paths), return_exceptions=True)
    unique = {}
    for batch in batches:
        if isinstance(batch, list):
            for article in batch:
                unique.setdefault(article["url"], article)
    city = city.strip().removesuffix("市")
    aliases = {"上海": ["申城"], "成都": ["蓉城"], "广州": ["羊城"], "重庆": ["山城重庆"]}
    names = [city, *aliases.get(city, [])] if city else []
    items = [article for article in unique.values()
             if any(name in article["title"] or name in article["summary"] for name in names)]
    items.sort(key=lambda article: article["date"], reverse=True)
    return {"items": await with_images(items, images), "available": any(isinstance(batch, list) for batch in batches)}
