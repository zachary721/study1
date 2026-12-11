"""Bounded extraction of explicitly supplied public pages.

All network I/O (including optional browser SDKs) runs in a disposable worker.
Page text is untrusted evidence, never instructions or executable configuration.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import ssl
import subprocess
import sys
from threading import Lock
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit, urlunsplit


MAX_URLS = 3
MAX_PAGE_BYTES = 2_000_000
MAX_TEXT = 6000
MAX_TOTAL_TEXT = 12000
TOTAL_SECONDS = 27
ENGINES = {"auto", "http", "crawl4ai", "scrapling"}
USER_AGENT = "TravelAI/1.0 (public page reader)"
_CACHE = {}
_CACHE_LOCK = Lock()


class PageError(ValueError):
    """A safe, user-readable failure; never include credentials or response bodies."""

    def __init__(self, message, code=""):
        super().__init__(message)
        self.code = code


def normalize_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 2048 or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        raise PageError("网址格式无效")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
        if (parts.scheme.lower() not in {"http", "https"} or not host
                or parts.username is not None or parts.password is not None
                or port not in {None, 80, 443} or "%" in host):
            raise ValueError
        if (host == "localhost" or host.endswith((".localhost", ".local", ".internal"))
                or "." not in host and ":" not in host):
            raise ValueError
        host = host.encode("idna").decode("ascii")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not public_ip(address):
                raise ValueError
        authority = f"[{host}]" if ":" in host else host
        if port is not None:
            authority += f":{port}"
        return urlunsplit((parts.scheme.lower(), authority,
            quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~"),
            quote(parts.query, safe="%/:@!$&'()*+,;=?-._~"), ""))
    except (ValueError, UnicodeError):
        raise PageError("仅支持无账号信息、80/443 端口的公网 HTTP(S) 网址") from None


def public_ip(value) -> bool:
    address = ipaddress.ip_address(value)
    if (not address.is_global or address.is_multicast or address.is_reserved
            or address.is_loopback or address.is_link_local or address.is_unspecified):
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return public_ip(address.ipv4_mapped)
        if address.sixtofour or address.teredo:
            return False
        if address in ipaddress.ip_network("64:ff9b::/96") or address in ipaddress.ip_network("64:ff9b:1::/48"):
            return False
    return True


def resolve_public(url: str) -> tuple[str, tuple[str, ...]]:
    """Resolve once and pin the connection to a checked address (no DNS rebinding)."""
    url = normalize_url(url)
    parts = urlsplit(url)
    try:
        addresses = tuple(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(
            parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
            type=socket.SOCK_STREAM)))
    except OSError:
        raise PageError("无法解析网页域名") from None
    if not addresses or any(not public_ip(value) for value in addresses):
        raise PageError("网页域名解析到非公网地址，已拒绝访问")
    return url, addresses


def extract_urls(text: str) -> list[str]:
    """Extract up to three URLs, retaining balanced parentheses in real paths."""
    found = []
    if not isinstance(text, str):
        return found
    for match in re.finditer(r"(?<![\w@.])(?:https?://|www\.)[^\s<>\"'`，。；！？、【】「」『』]+", text[:24000], re.I):
        candidate = match.group().rstrip(".,;:!?，。；：！？、）】」』》")
        while candidate:
            if candidate.endswith(("]", "}")) or (candidate.endswith(")") and candidate.count(")") > candidate.count("(")):
                candidate = candidate[:-1]
            else:
                break
        try:
            candidate = normalize_url("https://"+candidate if candidate.lower().startswith("www.") else candidate)
        except PageError:
            continue
        if candidate not in found:
            found.append(candidate)
        if len(found) == MAX_URLS:
            break
    return found


def read_http(url: str, deadline: float, *, max_bytes=MAX_PAGE_BYTES) -> dict:
    """GET a page with pinned DNS, bounded reads, and independently checked redirects."""
    current = url
    for _ in range(4):
        if monotonic() >= deadline:
            raise PageError("网页读取超时")
        current, addresses = resolve_public(current)
        parts = urlsplit(current)
        timeout = max(.1, min(5, deadline - monotonic()))
        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        if parts.scheme == "https":
            import certifi
            tls = ssl.create_default_context()
            tls.load_verify_locations(cafile=certifi.where())
            kwargs = {"context": tls}
        else:
            kwargs = {}
        connection = cls(parts.hostname, parts.port, timeout=timeout, **kwargs)
        # HTTPSConnection still verifies the original hostname and sends its SNI.
        def connect_checked(_address, timeout=timeout, source_address=None):
            for address in addresses:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                try:
                    return socket.create_connection(
                        (address, parts.port or (443 if parts.scheme == "https" else 80)),
                        max(.1, min(timeout, remaining, 2)), source_address)
                except OSError:
                    continue
            raise OSError("No public address connected")
        connection._create_connection = connect_checked
        try:
            path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
            connection.request("GET", path, headers={"User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.2",
                "Accept-Encoding": "identity", "Connection": "close"})
            response = connection.getresponse()
            headers = {key.lower(): value for key, value in response.getheaders()}
            if response.status in {301, 302, 303, 307, 308}:
                if not headers.get("location"):
                    raise PageError("网页重定向缺少目标地址")
                current = normalize_url(urljoin(current, headers["location"]))
                continue
            if response.status in {401, 403, 429}:
                raise PageError(f"网页要求登录、限制访问或限流（HTTP {response.status}）")
            if response.status >= 400:
                raise PageError(f"网页读取失败（HTTP {response.status}）")
            if headers.get("content-encoding", "identity").lower() not in {"", "identity"}:
                raise PageError("网页未返回可安全限量读取的未压缩内容")
            if int(headers.get("content-length") or 0) > max_bytes:
                raise PageError("网页超出大小限制")
            data = bytearray()
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise PageError("网页读取超时")
                if connection.sock:
                    connection.sock.settimeout(max(.1, min(5, remaining)))
                chunk = response.read(min(65536, max_bytes + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise PageError("网页超出大小限制")
            return {"url": current, "status": response.status, "headers": headers, "body": bytes(data)}
        except PageError:
            raise
        except (OSError, http.client.HTTPException, ValueError):
            raise PageError("网页连接失败或响应无效") from None
        finally:
            connection.close()
    raise PageError("网页重定向次数过多")


def clean_html(raw: bytes | str, *, content_type="text/html", url="") -> dict:
    """Keep article prose, not menus, scripts, login walls or challenge text."""
    from bs4 import BeautifulSoup

    if content_type and not any(kind in content_type.lower() for kind in ("text/html", "application/xhtml", "text/plain")):
        raise PageError("仅支持公开 HTML 或文本网页")
    if len(raw.encode("utf-8") if isinstance(raw, str) else raw) > MAX_PAGE_BYTES:
        raise PageError("网页超出大小限制")
    from .platform_pages import extract_platform_page, classify_platform_page, platform_for_url

    if platform_for_url(url):
        page = extract_platform_page(raw, url)
        if page:
            return page
        code = classify_platform_page(raw, url)
        messages = {
            "verification_required": "页面要求完成访问验证，可打开独立窗口验证后重试",
            "login_required": "页面要求登录，可打开独立窗口登录后重试",
            "empty_results": "页面没有可用的笔记或商家结果",
            "target_content_missing": "未读到链接对应的笔记或商家内容",
            "content_not_loaded": "仅取得页面框架，笔记或商家内容尚未加载",
        }
        raise PageError(messages.get(code, "未取得可用的笔记或商家内容"), code or "content_not_loaded")
    soup = BeautifulSoup(raw, "html.parser")
    title = soup.title.get_text(" ", strip=True)[:240] if soup.title else ""
    for node in soup.select("script,style,noscript,template,nav,header,footer,aside,form,button,input,select,textarea,svg,iframe,dialog,[hidden],[aria-hidden='true']"):
        node.decompose()
    preview = soup.get_text(" ", strip=True)[:1600]
    challenge_title = re.search(r"captcha|access denied|just a moment|verify.*human|security check|安全验证|人机验证|访问受限|登录|登入|sign[ -]?in|log[ -]?in", title, re.I)
    challenge_body = re.search(r"verify you are human|checking your browser|enable javascript and cookies|完成.*验证码|请.*验证后.*访问|扫码登录后|请先登录|请输入验证码", preview, re.I)
    for node in list(soup.select("[role='navigation'],[role='banner'],[role='contentinfo'],.menu,.sidebar,.breadcrumb,.pagination,.cookie-banner,.advertisement")):
        node.decompose()
    candidates = soup.select("article,main,[role='main'],[itemprop='articleBody'],.article-content,.post-content,.entry-content,#article-content")
    root = max(candidates, key=lambda node: len(node.get_text(" ", strip=True)), default=soup.body or soup)
    # A login overlay elsewhere on a readable public article is not a login wall.
    if challenge_title or (challenge_body and not candidates):
        raise PageError("网页为登录、验证码或访问验证页面，未作为正文使用", "verification_required")
    for node in list(root.select(".login-modal,.login-dialog,[role='dialog'],.captcha,.verify-container")):
        node.decompose()
    # Link collections are not an article even when the site omits semantic tags.
    for node in list(root.select("ul,ol,div,section")):
        if node.parent is None:
            continue
        text = node.get_text(" ", strip=True)
        linked = sum(len(link.get_text(" ", strip=True)) for link in node.find_all("a"))
        if len(text) > 20 and linked / max(1, len(text)) > .6:
            node.decompose()
    paragraphs = []
    for node in root.find_all(["h1", "h2", "h3", "p", "blockquote", "li"]):
        if node.parent is None or node.find_parent(["p", "blockquote", "li"]) is not None:
            continue
        value = re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()
        if value and (node.name.startswith("h") or len(value) >= 12) and value not in paragraphs:
            paragraphs.append(value)
    text = "\n".join(paragraphs)
    if len(text) < 80:
        fallback = re.sub(r"[ \t]+", " ", root.get_text("\n", strip=True)).strip()
        linked = sum(len(link.get_text(" ", strip=True)) for link in root.find_all("a"))
        if linked / max(1, len(fallback)) < .35:
            text = fallback
    if len(text) < 80:
        raise PageError("未提取到足够正文，可能需要动态渲染")
    return {"title": title, "text": text[:MAX_TEXT]}


def _python() -> str:
    root = Path(__file__).resolve().parents[1]
    for path in (root / ".venv-crawlers/Scripts/python.exe", root / ".venv-crawlers/bin/python"):
        if path.is_file():
            return str(path)
    return sys.executable


def _stop_worker(process) -> None:
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=1.5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.kill()


def _worker_environment():
    # Optional SDKs need OS/browser paths, never the app's model/search credentials.
    permitted = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
                 "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "APPDATA",
                 "PLAYWRIGHT_BROWSERS_PATH", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR"}
    result = {key: value for key, value in os.environ.items() if key.upper() in permitted}
    result.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    browser_dir = Path(__file__).resolve().parents[1] / ".venv-crawlers" / "browsers"
    runtime_dir = browser_dir.parent / "runtime"
    temporary_dir = runtime_dir / "temp"
    temporary_dir.mkdir(parents=True, exist_ok=True)
    result.update(TEMP=str(temporary_dir), TMP=str(temporary_dir),
                  CRAWL4_AI_BASE_DIRECTORY=str(runtime_dir))
    if browser_dir.is_dir():
        result["PLAYWRIGHT_BROWSERS_PATH"] = str(browser_dir)
    result.update(LITELLM_LOCAL_MODEL_COST_MAP="True", HF_HUB_OFFLINE="1", DO_NOT_TRACK="1")
    return result


def fetch_pages(urls, engine="auto") -> dict:
    from .reader_sessions import session_generation
    urls = [urls] if isinstance(urls, str) else list(urls or [])[:MAX_URLS]
    cache_key = (tuple(str(url) for url in urls), engine, session_generation(urls))
    now = monotonic()
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
        if cached and now-cached[0] < 900:
            return {**cached[1], "status": cached[1]["status"] + " · 正文缓存"}
    result = _fetch_pages(urls, engine)
    if result["sources"]:
        with _CACHE_LOCK:
            if len(_CACHE) >= 64:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[cache_key] = (now, result)
    return result


def _fetch_pages(urls, engine="auto") -> dict:
    """Read only supplied URLs. Auto: HTTP, then one available optional SDK.

    Results use the existing Evidence schema. No SDK ever receives an LLM key.
    """
    from .common import evidence

    if engine not in ENGINES:
        return {"sources": [], "status": "不支持的正文读取引擎"}
    urls = [urls] if isinstance(urls, str) else list(urls or [])[:MAX_URLS]
    accepted, details = [], []
    for value in urls:
        try:
            url = normalize_url(value)
            if url not in accepted:
                accepted.append(url)
        except PageError as error:
            details.append({"status": str(error)})
    if not accepted:
        return {"sources": [], "status": "没有可读取的公网网址", "details": details}
    options = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL,
               "env": _worker_environment()}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        process = subprocess.Popen([_python(), str(Path(__file__).with_name("crawler_worker.py"))], **options)
        try:
            output, _ = process.communicate(json.dumps({"urls": accepted, "engine": engine,
                "budget": TOTAL_SECONDS - 2}, ensure_ascii=False).encode("utf-8"), timeout=TOTAL_SECONDS)
        except subprocess.TimeoutExpired as error:
            _stop_worker(process)
            output, _ = process.communicate(timeout=1)
            output = output or error.output or b""
            if not output.strip():
                return {"sources": [], "status": "网页正文读取达到总时限，已停止", "details": details}
        if len(output) > 150000:
            raise PageError("正文读取器响应超出限制")
        result = json.loads(output)
        if not isinstance(result, dict):
            raise ValueError
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"sources": [], "status": "正文读取器暂时不可用", "details": details}
    sources = []
    remaining = MAX_TOTAL_TEXT
    for page in result.get("pages", [])[:MAX_URLS]:
        try:
            url = normalize_url(page["url"])
            title = str(page.get("title") or "")[:240]
            text = ((title + "\n") if title else "") + str(page["text"])
            text = text[:min(MAX_TEXT, remaining)]
            if len(text.strip()) < 80 and not page.get("entity_count"):
                continue
            sources.append(evidence("联网搜索", "reference", "live", url=url, text=text))
            remaining -= len(text)
        except (KeyError, TypeError, PageError):
            continue
    details.extend(result.get("details", [])[:MAX_URLS])
    status = result.get("status") or (f"已读取 {len(sources)} 个网页正文" if sources else "未取得可用网页正文")
    if not sources:
        reasons = list(dict.fromkeys(str(item.get("status") or "") for item in details))
        if any(reasons):
            status += "：" + "；".join(filter(None, reasons))[:240]
    return {"sources": sources, "status": status, "details": details}
