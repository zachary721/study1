"""Visible independent Edge session, launched only by explicit open_session()."""
from __future__ import annotations

from contextlib import redirect_stdout
import json
from pathlib import Path
import sys
from time import monotonic, time

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from travelai.adapters.public_proxy import PublicProxy
from travelai.adapters.reader_sessions import (
    TTL_SECONDS, _meta, _platform, _session_url, heartbeat, load_snapshot, save_snapshot,
)


def run(payload):
    platform = _platform(payload["platform"])
    url = _session_url(platform, payload.get("url"))
    instance = payload["instance"]
    if _meta(platform).get("instance") != instance:
        return
    lifetime = min(TTL_SECONDS, max(0, float(payload["expires_at"])-time()))
    if lifetime <= 0:
        return
    deadline = monotonic()+lifetime
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        heartbeat(platform, instance, opened=False, error="browser_dependency_missing")
        return
    browser, context = None, None
    error_code = None
    try:
        with PublicProxy(deadline, max_bytes=120_000_000) as proxy, sync_playwright() as playwright:
            # Playwright launch creates a temporary profile. No installed Edge
            # profile/user-data directory or existing browser is ever attached.
            browser = playwright.chromium.launch(channel="msedge", headless=False,
                proxy={"server": proxy, "bypass": ""},
                args=["--disable-background-networking", "--disable-sync", "--no-first-run", "--disable-quic",
                      "--proxy-bypass-list=<-loopback>",
                      "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
            context = browser.new_context(storage_state=load_snapshot(platform),
                service_workers="block", accept_downloads=False, ignore_https_errors=False)
            context.route_web_socket("**/*", lambda socket: socket.close())
            page = context.new_page()
            heartbeat(platform, instance, opened=True)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=8000)
            except Exception:
                # The visible window remains useful for user-driven navigation.
                pass
            last_snapshot = 0
            while monotonic() < deadline and browser.is_connected() and context.pages:
                if _meta(platform).get("instance") != instance:
                    break
                if monotonic()-last_snapshot >= 2:
                    save_snapshot(platform, context.storage_state())
                    if not heartbeat(platform, instance, opened=True):
                        break
                    last_snapshot = monotonic()
                try:
                    context.pages[0].wait_for_timeout(500)
                except Exception:
                    if not browser.is_connected() or not context.pages:
                        break
            if browser.is_connected() and _meta(platform).get("instance") == instance:
                try:
                    save_snapshot(platform, context.storage_state())
                except Exception:
                    pass
            browser.close()
    except Exception:
        # No URL, cookie values, storage contents, page text or SDK traceback.
        error_code = "session_unavailable"
        return
    finally:
        heartbeat(platform, instance, opened=False, error=error_code)


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read(12000))
        with redirect_stdout(sys.stderr):
            run(payload)
    except Exception:
        # Parent uses heartbeat; stdout/stderr never carry state or URLs.
        return


if __name__ == "__main__":
    main()
