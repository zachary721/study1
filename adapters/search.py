"""Selectable web search and opt-in page reading, with source evidence."""
import os
import re
from functools import lru_cache
from statistics import median
from urllib.parse import urlsplit

import httpx

from .common import evidence, normalized
from .webpages import extract_urls, fetch_pages as read_pages
from ..repository import SQLiteTrips


PROVIDERS = {"serper": "Serper", "deepseek": "DeepSeek Search API"}


def search_kind(question):
    for words, tag, category in [
        ("面包|烘焙|蛋糕|bakery", '["shop"~"bakery|pastry"]', "餐厅"),
        ("咖啡|茶馆|下午茶|cafe", '["amenity"="cafe"]', "餐厅"),
        ("餐厅|美食|吃|餐馆|饭店", '["amenity"="restaurant"]', "餐厅"),
        ("酒吧|夜生活|bar", '["amenity"~"bar|pub"]', "活动"),
        ("博物馆|展览|美术馆", '["tourism"~"museum|gallery"]', "景点"),
        ("公园|散步", '["leisure"="park"]', "景点"),
    ]:
        if re.search(words, question, re.I):
            return tag, category
    return '["tourism"~"attraction|museum"]', "景点"


def search_configuration(repository=None, *, provider=None):
    repo = repository or SQLiteTrips()
    provider = provider or repo.setting("search_provider") or os.getenv("TRAVELAI_SEARCH_PROVIDER", "serper")
    provider = provider.strip().lower()
    if provider not in PROVIDERS:
        provider = "serper"
    if provider == "serper":
        key = repo.setting("search_api_key") or os.getenv("TRAVELAI_SEARCH_API_KEY", "")
    else:
        key = repo.setting("deepseek_search_api_key") or os.getenv("TRAVELAI_DEEPSEEK_SEARCH_KEY", "")
        if not key:
            model = repo.ai_settings() or {
                "base_url": os.getenv("TRAVELAI_AI_BASE_URL", ""),
                "api_key": os.getenv("TRAVELAI_AI_KEY", ""),
            }
            # Never send an OpenAI-compatible proxy's key to DeepSeek.
            try:
                if urlsplit(model["base_url"]).hostname == "api.deepseek.com":
                    key = model["api_key"]
            except (ValueError, KeyError, TypeError):
                pass
    return provider, (key or "").strip()


def expanded_search(city, question, center, period, *, provider=None, key=None, repository=None):
    if provider is None or key is None:
        configured, secret = search_configuration(repository, provider=provider)
        provider = provider or configured
        key = secret if key is None else key
    return _expanded_search(city, question, center, period, provider, key)


@lru_cache(maxsize=64)
def _expanded_search(city, question, center, period, provider, key):
    """Provider and credentials partition the 15-minute search cache."""
    label = PROVIDERS.get(provider, "搜索服务")
    result = {"places": [], "sources": [], "provider": provider, "provider_label": label}
    if provider not in PROVIDERS:
        return {**result, "status": "搜索服务设置无效"}
    if not key:
        return {**result, "status": label + " 尚未配置密钥，请在 AI 设置中填写"}
    try:
        if provider == "deepseek":
            response = httpx.post("https://api.deepseek.com/v1/tools/search",
                timeout=httpx.Timeout(10, connect=4),
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                json={"query": (city + " " + question).strip()[:128], "count": 6,
                      "ori_question": question[:128], "need_content": False})
        else:
            response = httpx.post("https://google.serper.dev/search",
                timeout=httpx.Timeout(10, connect=4), headers={"X-API-KEY": key},
                json={"q": city + " " + question[:160], "num": 6, "hl": "zh-cn"})
        response.raise_for_status()
        data = response.json()
        rows = data.get("results" if provider == "deepseek" else "organic", [])
        if not isinstance(rows, list):
            raise ValueError("Invalid search results")
        sources = []
        seen = set()
        for row in rows[:6]:
            if not isinstance(row, dict):
                continue
            url = row.get("url" if provider == "deepseek" else "link", "")
            if not isinstance(url, str) or url in seen:
                continue
            parts = urlsplit(url)
            if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
                continue
            seen.add(url)
            title = str(row.get("title") or "")
            summary = str(row.get("summary") or row.get("snippet") or "")
            if not (title or summary):
                continue
            sources.append(evidence("联网搜索", "guide", "live", url=url,
                                    text=(title + " · " + summary)[:1800]))
        return {**result, "sources": sources,
                "status": f"{label} 搜索完成（{len(sources)} 条）" if sources else label + " 暂无匹配结果"}
    except httpx.HTTPStatusError as exc:
        message = {401: "密钥无效", 402: "账户余额不足", 403: "访问受限", 429: "请求过于频繁"}.get(
            exc.response.status_code, "服务暂时不可用")
        return {**result, "status": label + "：" + message}
    except httpx.TimeoutException:
        return {**result, "status": label + " 搜索超时"}
    except (httpx.HTTPError, ValueError, TypeError):
        return {**result, "status": label + " 搜索暂时不可用"}


expanded_search.cache_clear = _expanded_search.cache_clear
expanded_search.cache_info = _expanded_search.cache_info


def search_for_trip(trip, question, period, *, fetch_pages=False, crawler="auto", repository=None):
    urls = extract_urls(question)
    if urls and fetch_pages:
        page = read_pages(urls, engine=crawler)
        return {"places": [], "provider_label": "网页抓取", **page}
    if urls:
        return {"places": [], "sources": [], "provider_label": "网页抓取",
                "status": "已识别网页链接；开启网页抓取后可读取正文，本次未读取该页面"}
    located = [p for p in trip["candidates"] if p.get("lat") is not None and p.get("lng") is not None]
    center = (round(median(p["lat"] for p in located), 3),
              round(median(p["lng"] for p in located), 3)) if located else None
    result = expanded_search(trip["request"]["destination"], question, center, period, repository=repository)
    if fetch_pages and result["sources"]:
        # Text-only questions always use auto, regardless of a stale UI selection.
        page = read_pages([str(record.url) for record in result["sources"][:2]], engine="auto")
        full_urls = {str(record.url) for record in page["sources"]}
        result = {**result, "sources": [*page["sources"],
                    *(record for record in result["sources"] if str(record.url) not in full_urls)][:8],
                  "status": result["status"] + " · " + page["status"]}
    names = {normalized(p["name"]) for p in trip["candidates"]}
    return {**result, "places": [p.model_copy(update={"external": normalized(p.name) not in names}, deep=True)
                               for p in result["places"]]}

