"""Pure static readers for public Xiaohongshu/Dianping page evidence.

No requests, JavaScript execution, cookies, signatures or font decryption. Only
the supplied page's target note/business, or actual cards on a listing page, are
accepted. A platform shell must NOT fall through to generic prose extraction.
"""
from __future__ import annotations

import html as html_module
import json
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup


MAX_HTML = 2_000_000
MAX_TEXT = 6000
MAX_ENTITIES = 12
_ID = re.compile(r"^[A-Za-z0-9_-]{3,100}$")
_BOILERPLATE = re.compile(r"^(?:登录|登入|注册|发现|发布|通知|消息|业务合作|创作中心|更多|暂无|暂无信息|验证中心|身份核实|小红书|大众点评|(?:请先|请|扫码)?登录(?:后|即可)?(?:查看|浏览|解锁|访问).{0,20}|(?:当前)?笔记(?:暂时)?(?:无法|不可)(?:浏览|查看))$")
_CHALLENGE = re.compile(r"验证码|人机验证|安全验证|验证中心|身份核实|captcha|access denied|verify.*human|just a moment", re.I)
_STATE = re.compile(r"(?:window\s*\.\s*|globalThis\s*\.\s*)?__INITIAL_STATE__\s*=")


def platform_for_url(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or parts.username or parts.password:
            return None
        host = (parts.hostname or "").lower().rstrip(".")
        if host == "xiaohongshu.com" or host.endswith(".xiaohongshu.com"):
            return "小红书"
        if host == "dianping.com" or host.endswith(".dianping.com"):
            return "大众点评"
    except (TypeError, ValueError):
        pass
    return None


def _identity(url: str, platform: str) -> str | None:
    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    pattern = r"/(?:explore|discovery/item)/([^/?#]+)(?:/|$)" if platform == "小红书" else r"/shop/([^/?#]+)(?:/|$)"
    match = re.search(pattern, path)
    return match[1] if match and _ID.fullmatch(match[1]) else None


def _list_page(url: str, platform: str) -> bool:
    path = urlsplit(url).path.rstrip("/")
    if platform == "小红书":
        return path in {"/search_result", "/search_result_ai", "/explore"}
    return bool(re.fullmatch(r"/[A-Za-z][A-Za-z0-9_-]*/ch\d+(?:/[A-Za-z0-9_-]+)*", path)
                or re.fullmatch(r"/search(?:/[^/]+)*", path))


def _clean(value, limit=1200) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    value = str(value)[:12000]
    for _ in range(2):
        decoded = html_module.unescape(value)
        if decoded == value:
            break
        value = decoded
    soup = BeautifulSoup(value, "html.parser")
    for node in soup.select("script,style,iframe,svg,object,template"):
        node.decompose()
    text = re.sub(r"[ \t\r\f\v]+", " ", soup.get_text("\n", strip=True)).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    # The site may publish a custom-font code point. Do not invent its meaning.
    if any(0xE000 <= ord(char) <= 0xF8FF for char in text):
        return ""
    return text[:limit]


def _meaningful(value: str) -> bool:
    return len(value.strip()) >= 2 and not _BOILERPLATE.fullmatch(value.strip())


def _balanced(source: str, start=0) -> str | None:
    """Scan an object/array/constructor argument without interpreting expressions."""
    if start >= len(source) or source[start] not in "{[(":
        return None
    stack, quoted, escaped = [], False, False
    pairs = {"}": "{", "]": "[", ")": "("}
    for index in range(start, min(len(source), start+MAX_HTML)):
        char = source[index]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "{[(":
            stack.append(char)
            if len(stack) > 128:
                return None
        elif char in "}])":
            if not stack or stack.pop() != pairs[char]:
                return None
            if not stack:
                return source[start:index+1]
    return None


def _json_value(source: str):
    """JSON plus inert undefined/Map/Set/Date placeholders, never eval/JS execution."""
    source = source.strip()
    if source.startswith("JSON.parse"):
        match = re.match(r'JSON\.parse\s*\(\s*', source)
        if not match:
            return None
        try:
            decoded, _ = json.JSONDecoder().raw_decode(source[match.end():])
            return _json_value(decoded) if isinstance(decoded, str) else None
        except (ValueError, RecursionError):
            return None
    # Some HTML generators entity-escape the entire JSON script.
    if re.match(r'[\[{]\s*(?:&quot;|&#(?:34|x22);)', source, re.I):
        source = html_module.unescape(source)
    raw = _balanced(source)
    if raw is None:
        return None
    tokens, index, quoted, escaped = [], 0, False, False
    while index < len(raw):
        char = raw[index]
        if quoted:
            tokens.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            index += 1
            continue
        if char == '"':
            quoted = True
        elif char.isalpha() or char in "_$":
            match = re.match(r"[A-Za-z_$][\w$]*", raw[index:])
            if not match:
                return None
            word = match[0]
            if word == "undefined":
                tokens.append("null")
                index += len(word)
                continue
            if word == "new":
                constructor = re.match(r"new\s+(?:Map|Set|Date)\s*", raw[index:])
                if not constructor:
                    return None
                args_start = index + constructor.end()
                args = _balanced(raw, args_start)
                if args is None or not args.startswith("("):
                    return None
                # These are framework state, not factual note/business text.
                tokens.append("null")
                index = args_start+len(args)
                continue
            tokens.append(word)
            index += len(word)
            continue
        tokens.append(char)
        index += 1
    try:
        return json.loads("".join(tokens), parse_constant=lambda _: None)
    except (ValueError, RecursionError):
        return None


def _states(soup):
    for script in soup.find_all("script", limit=160):
        code = script.string or script.get_text()
        if len(code) > MAX_HTML:
            continue
        if script.get("id") == "__NEXT_DATA__" or script.get("type", "").lower() == "application/json":
            value = _json_value(code)
            if isinstance(value, dict):
                yield value
        for marker in list(_STATE.finditer(code))[:2]:
            value = _json_value(code[marker.end():])
            if isinstance(value, dict):
                yield value


def _json_ld(soup):
    for script in soup.find_all("script", attrs={"type": re.compile(r"^application/ld\+json$", re.I)}, limit=30):
        value = _json_value(script.string or script.get_text())
        if isinstance(value, (dict, list)):
            queue = [(value, 0)]
            count = 0
            while queue and count < 200:
                item, depth = queue.pop(0)
                count += 1
                if depth > 8:
                    continue
                if isinstance(item, list):
                    queue.extend((child, depth+1) for child in item[:50])
                elif isinstance(item, dict):
                    yield item
                    for key in ("@graph", "mainEntity", "itemListElement", "item"):
                        if isinstance(item.get(key), (dict, list)):
                            queue.append((item[key], depth+1))


def _types(item):
    values = item.get("@type", [])
    return {str(value).rsplit("/", 1)[-1] for value in (values if isinstance(values, list) else [values])}


def _data_identity(item, platform):
    for key in ("url", "@id", "mainEntityOfPage"):
        value = item.get(key)
        if isinstance(value, dict):
            value = value.get("@id") or value.get("url")
        if isinstance(value, str):
            try:
                foreign_host = urlsplit(value).netloc and platform_for_url(value) != platform
            except ValueError:
                return None
            if foreign_host:
                return None
            identity = _identity(value, platform)
            if identity:
                return identity
    value = item.get("identifier")
    if isinstance(value, dict):
        value = value.get("value")
    return str(value) if isinstance(value, (str, int)) and _ID.fullmatch(str(value)) else None


def _public_node(node):
    for parent in [node, *node.parents]:
        if getattr(parent, "name", None) in {"aside", "nav", "footer", "header", "dialog", "template"}:
            return False
        attrs = getattr(parent, "attrs", {}) or {}
        classes = set(attrs.get("class", []))
        if ("hidden" in attrs or attrs.get("aria-hidden") == "true"
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style", ""), re.I)
                or classes.intersection({"recommend", "recommend-list", "related", "related-notes", "login-container", "login-modal"})):
            return False
    return True


def _note(item, identity):
    if not isinstance(item, dict) or str(item.get("noteId") or item.get("note_id") or identity) != identity:
        return None
    title = _clean(item.get("title") or item.get("displayTitle"), 240)
    body = _clean(item.get("desc") or item.get("articleBody"), 5200)
    if not (_meaningful(title) or _meaningful(body)):
        return None
    return {"id": identity, "title": title or body[:120], "text": "\n".join(filter(None, [title, body])),
            "content_scope": "note_body" if body else "title_only"}


def _xhs_detail(soup, url, identity):
    for state in _states(soup):
        note_root = state.get("note")
        if isinstance(note_root, dict):
            mapping = note_root.get("noteDetailMap")
            if isinstance(mapping, dict) and isinstance(mapping.get(identity), dict):
                result = _note(mapping[identity].get("note"), identity)
                if result:
                    return result, "initial_state"
        # A known H5 state surface; its own noteId is required, not a first-item guess.
        mobile = state.get("noteData")
        mobile = mobile.get("data", {}).get("noteData") if isinstance(mobile, dict) and isinstance(mobile.get("data"), dict) else None
        if isinstance(mobile, dict) and str(mobile.get("noteId") or mobile.get("note_id")) == identity:
            result = _note(mobile, identity)
            if result:
                return result, "initial_state"
    for item in _json_ld(soup):
        if _types(item).intersection({"Article", "BlogPosting", "SocialMediaPosting", "VideoObject"}) and _data_identity(item, "小红书") == identity:
            result = _note({"noteId": identity, "title": item.get("headline") or item.get("name"),
                            "desc": item.get("articleBody") or item.get("description")}, identity)
            if result:
                return result, "json_ld"
    # Detail DOM is accepted only in a target-bound note container.
    for container in soup.select("#noteContainer,.note-detail-mask .note-container,[data-note-id]"):
        if not _public_node(container):
            continue
        bound = container.get("data-note-id")
        if bound and bound != identity:
            continue
        title_node = container.select_one("#detail-title,.note-content .title")
        body_node = container.select_one("#detail-desc,.note-content .desc")
        if not body_node:
            continue
        result = _note({"noteId": identity, "title": title_node.get_text(" ", strip=True) if title_node else "",
                        "desc": body_node.get_text("\n", strip=True)}, identity)
        if result:
            return result, "detail_dom"
    return None


def _xhs_cards(soup, url):
    entities, seen = [], set()
    section = "search" if urlsplit(url).path.rstrip("/").startswith("/search_result") else "feed"
    for state in _states(soup):
        branch = state.get(section)
        feeds = branch.get("feeds") if isinstance(branch, dict) else None
        if isinstance(feeds, dict):
            feeds = feeds.get("value") if isinstance(feeds.get("value"), list) else feeds.get("_value")
        if not isinstance(feeds, list):
            continue
        for feed in feeds[:100]:
            if not isinstance(feed, dict) or feed.get("modelType") not in {None, "note"}:
                continue
            card = feed.get("noteCard")
            if not isinstance(card, dict):
                continue
            identity = str(feed.get("id") or card.get("noteId") or "")
            if not _ID.fullmatch(identity) or identity in seen:
                continue
            entity = _note(card, identity)
            if entity:
                entities.append(entity)
                seen.add(identity)
    for card in soup.select("section.note-item")[:100]:
        if not _public_node(card):
            continue
        link = next((node for node in card.select("a[href]") if _identity(urljoin(url, node["href"]), "小红书")), None)
        title = card.select_one(".title")
        if not link or not title:
            continue
        target = urljoin(url, link["href"])
        if platform_for_url(target) != "小红书":
            continue
        identity = _identity(target, "小红书")
        if identity in seen:
            continue
        entity = _note({"displayTitle": title.get_text(" ", strip=True)}, identity)
        if entity:
            entity["url"] = target
            entities.append(entity)
            seen.add(identity)
    return entities[:MAX_ENTITIES]


def _address(value):
    if isinstance(value, str):
        return _clean(value, 500)
    if isinstance(value, dict):
        return " ".join(filter(None, [_clean(value.get(key), 150) for key in
            ("addressRegion", "addressLocality", "streetAddress", "postalCode")]))
    return ""


def _business(item, identity):
    name = _clean(item.get("name"), 240)
    if not _meaningful(name):
        return None
    lines = [name]
    fields = {}
    for key, label, value in (
            ("description", "简介", _clean(item.get("description"), 1600)),
            ("address", "地址", _address(item.get("address"))),
            ("telephone", "电话", _clean(item.get("telephone"), 160)),
            ("price_range", "页面价格信息", _clean(item.get("priceRange"), 160))):
        if _meaningful(value):
            fields[key] = value
            lines.append(f"{label}：{value}")
    opening = item.get("openingHours")
    if isinstance(opening, list):
        opening = "；".join(_clean(value, 100) for value in opening[:10])
    if _meaningful(_clean(opening)):
        fields["opening_hours"] = _clean(opening, 500)
        lines.append("页面营业时间："+fields["opening_hours"])
    rating = item.get("aggregateRating")
    if isinstance(rating, dict) and _clean(rating.get("ratingValue"), 30):
        value = _clean(rating["ratingValue"], 30)
        scale = _clean(rating.get("bestRating"), 30)
        fields["rating_text"] = value + (f"（满分 {scale}）" if scale else "")
        lines.append("页面评分："+fields["rating_text"])
    # A bare name in an arbitrary JSON object is not verified business evidence.
    if not fields:
        return None
    return {"id": identity, "title": name, "text": "\n".join(lines), "fields": fields}


def _business_json(soup, url, target=None):
    result = []
    for item in _json_ld(soup):
        if not _types(item).intersection({"LocalBusiness", "Restaurant", "FoodEstablishment", "Bakery", "CafeOrCoffeeShop", "Store", "Hotel"}):
            continue
        identity = _data_identity(item, "大众点评")
        if not identity or (target is not None and identity != target):
            continue
        candidate_url = item.get("url")
        if isinstance(candidate_url, str) and platform_for_url(urljoin(url, candidate_url)) != "大众点评":
            continue
        entity = _business(item, identity)
        if entity:
            if isinstance(candidate_url, str):
                entity["url"] = urljoin(url, candidate_url)
            result.append(entity)
    return result


def _dom_fields(container, selectors):
    fields = {}
    for key, selector in selectors.items():
        node = container.select_one(selector)
        if node and _public_node(node):
            value = _clean(node.get("content") or node.get_text(" ", strip=True), 600)
            if _meaningful(value):
                fields[key] = value
    return fields


def _dianping(soup, url, target=None):
    entities = _business_json(soup, url, target)
    if target:
        container = soup.select_one("#basic-info")
        if container and _public_node(container):
            name = container.select_one(".shop-name")
            title = _clean(" ".join(name.find_all(string=True, recursive=False)), 240) if name else ""
            if not title and name:
                title = _clean(name.get_text(" ", strip=True), 240)
            fields = _dom_fields(container, {"地址": "[itemprop='street-address'],[itemprop='streetAddress'],#address",
                "页面人均": "#avgPriceTitle", "电话": ".tel", "其他公开信息": ".other"})
            if _meaningful(title) and fields:
                entities.insert(0, {"id": target, "title": title, "fields": fields,
                                    "text": title+"\n"+"\n".join(f"{key}：{value}" for key, value in fields.items())})
    else:
        for card in soup.select(".shop-list li,#shop-all-list li")[:100]:
            if not _public_node(card):
                continue
            link = card.select_one(".txt .tit a[href],.tit a[href]")
            if not link:
                continue
            candidate_url = urljoin(url, link["href"])
            identity = _identity(candidate_url, "大众点评")
            title = _clean(link.get_text(" ", strip=True), 240)
            if platform_for_url(candidate_url) != "大众点评" or not identity or not _meaningful(title):
                continue
            fields = _dom_fields(card, {"地址": ".tag-addr .addr", "标签": ".tag-addr .tag",
                "页面人均": ".mean-price", "页面评分": ".star_score", "推荐菜": ".recommend"})
            # URL + shop title are sufficient for a visible listing card; no
            # rating, price or cuisine is manufactured when those fields hide.
            entities.append({"id": identity, "url": candidate_url, "title": title, "fields": fields,
                "text": title+("\n"+"\n".join(f"{key}：{value}" for key, value in fields.items()) if fields else "")})
    seen, unique = set(), []
    for entity in entities:
        if entity["id"] not in seen:
            unique.append(entity)
            seen.add(entity["id"])
    return unique[:1 if target else MAX_ENTITIES]


def _soup(source):
    if not isinstance(source, (str, bytes)) or len(source) > MAX_HTML:
        return None
    if isinstance(source, str) and len(source.encode("utf-8")) > MAX_HTML:
        return None
    return BeautifulSoup(source, "html.parser")


def extract_platform_page(source: str | bytes, url: str) -> dict | None:
    """Return target-bound facts, or None. The original URL/query is preserved."""
    platform = platform_for_url(url)
    if not platform:
        return None
    soup = _soup(source)
    if soup is None:
        return None
    identity = _identity(url, platform)
    extraction = "static_cards"
    if platform == "小红书" and identity:
        detail = _xhs_detail(soup, url, identity)
        if not detail:
            return None
        entity, extraction = detail
        entities = [entity]
    elif platform == "小红书" and _list_page(url, platform):
        entities = _xhs_cards(soup, url)
    elif platform == "大众点评" and (identity or _list_page(url, platform)):
        entities = _dianping(soup, url, identity)
    else:
        return None
    if not entities:
        return None
    title = entities[0]["title"] if identity else _clean(soup.title.get_text(" ", strip=True), 240) if soup.title else platform+"公开列表"
    text = "\n\n".join(entity["text"] for entity in entities)[:MAX_TEXT]
    return {"url": url, "platform": platform, "title": title, "text": text,
            "page_type": "detail" if identity else "list", "entity_count": len(entities),
            "entities": entities, "extraction": extraction, "untrusted": True}


def classify_platform_page(source: str | bytes, url: str) -> str | None:
    """Failure reason only; call after extraction returns None, not before it."""
    soup = _soup(source)
    if soup is None:
        return "invalid_page"
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if (urlsplit(url).hostname or "").lower() == "verify.meituan.com" or _CHALLENGE.search(title):
        return "verification_required"
    for node in soup.select("script,style,nav,header,footer,aside,template"):
        node.decompose()
    text = soup.get_text(" ", strip=True)
    if _CHALLENGE.search(text[:500]):
        return "verification_required"
    if re.search(r"登录|登入|sign[ -]?in|log[ -]?in", title, re.I) or re.search(r"请先登录|登录后(?:查看|浏览)|扫码登录|登录即可", text[:1500]):
        return "login_required"
    if re.search(r"暂无(?:相关|搜索)?结果|没有找到相关|未找到相关|无搜索结果", text):
        return "empty_results"
    platform = platform_for_url(url)
    if platform and _identity(url, platform):
        return "target_content_missing"
    return "content_not_loaded" if platform else None
