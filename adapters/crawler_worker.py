"""Isolated readers with real browser networking through a public-only proxy."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeout
from contextlib import redirect_stdout
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic
from urllib.parse import urlsplit

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from travelai.adapters.webpages import (
    ENGINES, MAX_PAGE_BYTES, MAX_TEXT, MAX_TOTAL_TEXT, MAX_URLS,
    PageError, clean_html, normalize_url, read_http, resolve_public,
)
from travelai.adapters.public_proxy import PublicProxy
from travelai.adapters.reader_sessions import state_path
from travelai.adapters.platform_pages import platform_for_url


class BrowserGuard:
    """Preserve page requests and cookies; constrain destinations and mutations."""

    def __init__(self, url, deadline):
        self.url = normalize_url(url)
        self.deadline = deadline
        self.final_url = self.url
        self.document_seen = False
        self.documents = 0
        self.document_error = ""
        self.installed = False
        self.count = 0
        self.gate = asyncio.Semaphore(2)

    async def install(self, page, context=None, **kwargs):
        context = context or page.context
        self.page = page
        if not callable(getattr(context, "route_web_socket", None)):
            raise PageError("浏览器不支持完整请求拦截，请更新爬虫浏览器依赖")
        await context.route("**/*", self.route)
        await context.route_web_socket("**/*", lambda socket: socket.close())
        await context.add_init_script("""(() => {
          for (const key of ['RTCPeerConnection','webkitRTCPeerConnection','WebTransport','Worker','SharedWorker']) {
            try { Object.defineProperty(globalThis,key,{value:undefined,configurable:false}); } catch (_) {}
          }
          try { navigator.serviceWorker.register = () => Promise.reject(new Error('Workers disabled')); } catch (_) {}
        })();""")
        self.installed = True
        return page

    async def route(self, route):
        request = route.request
        main = False
        try:
            url = normalize_url(request.url)
            if monotonic() >= self.deadline:
                raise PageError("请求超出读取范围")
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                if request.method != "POST" or request.resource_type not in {"xhr", "fetch"} or not read_only_post(url):
                    raise PageError("已忽略与正文无关的数据提交")
            if request.resource_type == "document":
                main = request.frame == self.page.main_frame
                if request.frame.page != self.page:
                    raise PageError("不自动打开其他页面")
                if main:
                    self.documents += 1
                    if self.documents > 6:
                        raise PageError("网页跳转次数过多")
                    self.document_seen = True
                    self.final_url = url
            elif request.resource_type not in {"script", "xhr", "fetch", "stylesheet"}:
                raise PageError("已忽略非正文资源")
            self.count += 1
            if self.count > 120:
                raise PageError("网页资源数量超出限制")
            async with self.gate:
                await asyncio.to_thread(resolve_public, url)
            # The proxy validates and pins the connection again. TLS and HTTP
            # headers remain browser-native, including first-party Cookie state.
            await route.continue_()
        except Exception as error:
            if main:
                self.document_error = str(error) if isinstance(error, PageError) else "浏览器主页面读取失败"
            await route.abort()

    def check(self):
        if not self.installed or not self.document_seen:
            raise PageError("浏览器未建立安全请求拦截，已停止读取")
        if self.document_error:
            raise PageError(self.document_error)


FLAGS = ["--disable-background-networking", "--disable-sync", "--disable-quic", "--proxy-bypass-list=<-loopback>",
         "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]


def platform_name(url):
    host=(urlsplit(url).hostname or "").lower()
    if host=="xiaohongshu.com" or host.endswith(".xiaohongshu.com") or host in {"xhslink.com","www.xhslink.com"}:
        return "xiaohongshu"
    if host=="dianping.com" or host.endswith(".dianping.com") or host in {"dpurl.cn","www.dpurl.cn"}:
        return "dianping"
    return None


def read_only_post(url):
    parts=urlsplit(url)
    if platform_name(url)=="xiaohongshu":
        return bool(re.fullmatch(r"/api/sns/web/v[12]/(?:search/(?:notes|recommend|suggest)|feed|note/detail)/?",parts.path))
    if platform_name(url)=="dianping":
        return bool(re.fullmatch(r"/ajax/json/(?:shoplist|shopDynamic|shopDetail)/[A-Za-z0-9/_-]+",parts.path))
    return False


async def wait_for_content(page,url,deadline):
    """Wait for useful DOM or hydration, not network-idle on polling pages."""
    limit=min(deadline,monotonic()+(7 if platform_name(url) else 2))
    previous=None
    while monotonic()<limit:
        html=await page.content()
        try:
            result=clean_html(html,url=url)
            if result['text']==previous:
                return result
            previous=result['text']
        except PageError as error:
            if error.code == "verification_required":
                raise
            previous=None
        await asyncio.sleep(.45)
    return clean_html(await page.content(),url=url)


async def final_page_url(page, guard):
    # Browser route hooks do not fire for every HTTP redirect in a chain.
    # The proxy still pins every connection; validate the observed final URL too.
    final = normalize_url(page.url)
    await asyncio.to_thread(resolve_public, final)
    guard.final_url = final


def extraction_url(original, final):
    # Resolve share shortlinks into the platform parser, while a supplied
    # concrete note/shop URL remains bound to its requested content identity.
    return original if platform_for_url(original) else final


def installed_browser():
    if sys.platform == "win32":
        for channel, filename in (
            ("msedge", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
            ("msedge", "C:/Program Files/Microsoft/Edge/Application/msedge.exe"),
            ("chrome", "C:/Program Files/Google/Chrome/Application/chrome.exe"),
        ):
            if Path(filename).is_file():
                return channel, filename
    return None, None


async def crawl4ai_page(url, deadline):
    try:
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode
    except ImportError:
        raise PageError("缺少 Crawl4AI 依赖，请在隔离爬虫环境安装 requirements-crawlers.txt") from None
    guard = BrowserGuard(url, deadline)
    captured = {}
    async def ready(page, **kwargs):
        try:
            await final_page_url(page, guard)
            captured["page"] = await wait_for_content(page, extraction_url(url, guard.final_url), deadline)
        except PageError as error:
            captured["error"] = error
        return page
    saved = state_path(url)
    with PublicProxy(deadline) as proxy:
        channel, _ = installed_browser()
        config = BrowserConfig(headless=True, verbose=False, use_persistent_context=False, enable_stealth=True,
                               channel=channel or "chromium", chrome_channel=channel or "chromium",
                               accept_downloads=False, ignore_https_errors=False,
                               storage_state=str(saved) if saved else None,
                               proxy_config={"server": proxy}, extra_args=FLAGS)
        async with AsyncWebCrawler(config=config) as crawler:
            crawler.crawler_strategy.set_hook("on_page_context_created", guard.install)
            crawler.crawler_strategy.set_hook("before_retrieve_html", ready)
            result = await crawler.arun(url=url, config=CrawlerRunConfig(
                cache_mode=CacheMode.BYPASS, page_timeout=10000, wait_until="domcontentloaded",
                delay_before_return_html=0, process_iframes=False, scan_full_page=False,
                screenshot=False, pdf=False, verbose=False))
            guard.check()
            if not result.success:
                raise PageError("Crawl4AI 未能完成网页读取（请确认浏览器已安装）")
            if captured.get("error"):
                raise captured["error"]
            return {**(captured.get("page") or clean_html(result.html or result.cleaned_html or "",
                url=extraction_url(url, guard.final_url))), "url": guard.final_url}


async def scrapling_page(url, deadline):
    # Reuse the installed Playwright Chromium instead of downloading a second
    # browser for the isolated Scrapling process.
    _, executable = installed_browser()
    if executable:
        os.environ["SCRAPLING_EXECUTABLE_PATH"] = executable
    elif os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        from playwright.async_api import async_playwright
        async with async_playwright() as driver:
            os.environ["SCRAPLING_EXECUTABLE_PATH"] = driver.chromium.executable_path
    try:
        from scrapling.fetchers import AsyncStealthySession
    except ImportError:
        raise PageError("缺少 Scrapling fetchers 依赖，请在隔离爬虫环境安装 requirements-crawlers.txt") from None
    guard = BrowserGuard(url, deadline)
    captured = {}
    async def ready(page):
        try:
            await final_page_url(page, guard)
            captured["page"] = await wait_for_content(page, extraction_url(url, guard.final_url), deadline)
        except PageError as error:
            captured["error"] = error
    with PublicProxy(deadline) as proxy:
        async with AsyncStealthySession(headless=True, max_pages=1, timeout=10000,
                network_idle=False, wait=0, solve_cloudflare=False, google_search=False,
                block_webrtc=True, proxy={"server": proxy}, page_setup=guard.install,
                page_action=ready,
                extra_flags=FLAGS, additional_args={"service_workers": "block", "accept_downloads": False,
                                                     "ignore_https_errors": False}) as session:
            saved = state_path(url)
            if saved:
                await session.load_state(saved)
            response = await session.fetch(url)
            guard.check()
            if captured.get("error"):
                raise captured["error"]
            if int(response.status) in {401, 403, 429}:
                raise PageError("Scrapling 遇到登录、访问验证或限流")
            return {**(captured.get("page") or clean_html(response.body,
                url=extraction_url(url, guard.final_url))), "url": guard.final_url}


def optional_engine(url=""):
    names = ("scrapling", "crawl4ai") if platform_name(url) else ("crawl4ai", "scrapling")
    for name in names:
        if importlib.util.find_spec(name) is not None:
            return name
    return None


def fetch_one(url, engine, deadline):
    url = normalize_url(url)
    used = engine
    if engine in {"auto", "http"}:
        try:
            if engine == "auto" and state_path(url):
                raise PageError("已保存独立会话，直接使用浏览器读取", "session_available")
            response = read_http(url, min(deadline, monotonic()+(3 if platform_name(url) else 6)))
            return {**clean_html(response["body"], content_type=response["headers"].get("content-type", ""),
                url=extraction_url(url, response["url"])), "url": response["url"], "engine": "http"}
        except PageError as error:
            # A browser can load the public page or an explicitly saved session.
            # No automated CAPTCHA solving or credential acquisition takes place.
            retryable = error.code or "足够正文" in str(error) or (platform_name(url) and "HTTP" in str(error))
            if engine == "http" or not retryable:
                raise
            used = optional_engine(url)
            if not used:
                raise PageError("普通读取未发现正文，且未安装可选爬虫依赖") from None
    if deadline - monotonic() < 2:
        raise PageError("正文读取预算不足，未启动浏览器")
    function = crawl4ai_page if used == "crawl4ai" else scrapling_page
    try:
        result = asyncio.run(asyncio.wait_for(function(url, deadline), timeout=min(21, deadline-monotonic())))
    except PageError:
        raise
    except (asyncio.TimeoutError, TimeoutError):
        raise PageError(f"{used} 网页读取超时") from None
    except Exception as error:
        # SDK diagnostics go to stderr; a page body/secret must never enter status.
        print(f"{used}: {type(error).__name__}", file=sys.stderr)
        raise PageError(f"{used} 读取失败，请确认依赖和浏览器已安装") from None
    return {**result, "engine": used}


def run(payload):
    engine = payload.get("engine", "auto")
    if engine not in ENGINES:
        return {"pages": [], "status": "不支持的正文读取引擎"}
    deadline = monotonic() + min(26, max(1, float(payload.get("budget", 26))))
    urls = list(dict.fromkeys(normalize_url(url) for url in payload.get("urls", [])[:MAX_URLS]))
    pages, details = {}, {}
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="page-reader")
    jobs = {pool.submit(fetch_one, url, engine, deadline): (index, url) for index, url in enumerate(urls)}
    try:
        for future in as_completed(jobs, timeout=max(.1, deadline-monotonic())):
            index, url = jobs[future]
            try:
                pages[index] = future.result()
                details[index] = {"url": url, "engine": pages[index]["engine"], "status": "正文已读取",
                                  **{k: pages[index][k] for k in ("platform", "page_type", "entity_count", "extraction") if k in pages[index]}}
            except PageError as error:
                details[index] = {"url": url, "status": str(error), "code": error.code}
            except Exception:
                details[index] = {"url": url, "status": "网页正文处理失败"}
    except FuturesTimeout:
        pass
    finally:
        for future, (index, url) in jobs.items():
            if index not in details:
                future.cancel()
                details[index] = {"url": url, "status": "达到网页读取总时限"}
        pool.shutdown(wait=False, cancel_futures=True)
    ordered = []
    remaining = MAX_TOTAL_TEXT
    for index in sorted(pages):
        page = pages[index]
        page["text"] = page["text"][:min(MAX_TEXT, remaining)]
        if len(page["text"]) >= 80 or page.get("entity_count"):
            ordered.append(page)
            remaining -= len(page["text"])
    engines = "、".join(dict.fromkeys(page["engine"] for page in ordered))
    status = f"已读取 {len(ordered)} 个网页正文（{engines}）" if ordered else "未取得可用网页正文"
    return {"pages": ordered, "details": [details[index] for index in sorted(details)], "status": status}


def main():
    output = sys.stdout
    try:
        raw = sys.stdin.buffer.read(20000)
        with redirect_stdout(sys.stderr):
            result = run(json.loads(raw))
    except Exception:
        result = {"pages": [], "status": "正文读取请求无效"}
    output.write(json.dumps(result, ensure_ascii=False))
    output.flush()


if __name__ == "__main__":
    main()
