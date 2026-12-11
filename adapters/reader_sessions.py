"""Explicit, isolated reading sessions. Public status never contains auth state.

``saved`` only means a local storage-state file exists; it is not a login check.
The helper opens its own temporary Edge profile, never the user's main profile.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Lock
from time import time
from urllib.parse import urlsplit
from uuid import uuid4

from .webpages import _python, _worker_environment, normalize_url, PageError


SESSION_ROOT = Path(__file__).resolve().parents[1] / "data" / "reader-sessions"
TTL_SECONDS = 30 * 60
HEARTBEAT_SECONDS = 12
MAX_STATE_BYTES = 2_000_000
PLATFORMS = {
    "xiaohongshu": {"domains": ("xiaohongshu.com", "xhslink.com"),
                   "url": "https://www.xiaohongshu.com/explore", "label": "小红书"},
    "dianping": {"domains": ("dianping.com", "meituan.com", "dpurl.cn"),
                "url": "https://www.dianping.com/", "label": "大众点评"},
}
_LOCK = Lock()
_PROCESSES = {}
_ERROR_MESSAGES = {
    "launch_failed": "独立窗口未能启动，请检查爬虫环境与 Edge 安装",
    "browser_dependency_missing": "独立阅读器缺少浏览器依赖，请检查爬虫环境",
    "session_unavailable": "独立阅读窗口已关闭或暂不可用，请重试",
}


def _platform(platform):
    if platform not in PLATFORMS:
        raise ValueError("仅支持小红书和大众点评独立阅读窗口")
    return platform


def _domain_allowed(platform, domain):
    if not isinstance(domain, str):
        return False
    domain = domain.lower().lstrip(".").rstrip(".")
    return any(domain == root or domain.endswith("."+root) for root in PLATFORMS[platform]["domains"])


def _url_platform(url):
    try:
        parts = urlsplit(normalize_url(url))
    except (PageError, TypeError, ValueError):
        return None
    return next((platform for platform in PLATFORMS if _domain_allowed(platform, parts.hostname)), None)


def _session_url(platform, url):
    try:
        url = normalize_url(url or PLATFORMS[platform]["url"])
    except (PageError, TypeError, ValueError):
        raise ValueError("请输入对应平台的公开 HTTP(S) 网址") from None
    if _url_platform(url) != platform:
        raise ValueError("网址与所选阅读平台不一致")
    return url


def _directory(platform):
    return SESSION_ROOT / _platform(platform)


def _read_json(path, limit=16000):
    try:
        if path.stat().st_size > limit:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".reader-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            os.chmod(temporary, 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_meta(platform, meta):
    _atomic_write(_directory(platform)/"session.json", json.dumps(meta, separators=(",", ":")).encode("utf-8"))


def _meta(platform):
    return _read_json(_directory(platform)/"session.json") or {}


def _saved_path(platform):
    path = _directory(platform)/"state.json"
    try:
        if (path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_STATE_BYTES
                and path.resolve().is_relative_to(SESSION_ROOT.resolve())):
            return path
    except OSError:
        pass
    return None


def state_path(url) -> Path | None:
    """Internal only: existing, platform-scoped state file for a public URL."""
    platform = _url_platform(url)
    return _saved_path(platform) if platform else None


def session_generation(urls) -> tuple:
    """Hashable cache generation: ((platform, mtime_ns, size), ...)."""
    urls = [urls] if isinstance(urls, str) else list(urls or [])[:32]
    platforms = sorted({platform for url in urls if (platform := _url_platform(url))})
    values = []
    for platform in platforms:
        path = _saved_path(platform)
        try:
            stat = path.stat() if path else None
        except OSError:
            stat = None
        values.append((platform, stat.st_mtime_ns if stat else 0, stat.st_size if stat else 0))
    return tuple(values)


def _status(platform):
    now = time()
    meta = _meta(platform)
    opened = False
    try:
        beat, started, expires = (float(meta.get(key, 0)) for key in ("heartbeat_at", "started_at", "expires_at"))
        opened = (meta.get("open") is True and all(math.isfinite(value) for value in (beat, started, expires))
                  and -2 <= now-beat <= HEARTBEAT_SECONDS and 0 <= now-started <= TTL_SECONDS
                  and now < expires <= started+TTL_SECONDS+1)
    except (TypeError, ValueError):
        pass
    process = _PROCESSES.get(platform)
    if process is not None and process.poll() is not None:
        opened = False
    path = _saved_path(platform)
    updated = None
    if path:
        try:
            updated = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
        except OSError:
            path = None
    result = {"open": bool(opened), "saved": path is not None, "updated_at": updated}
    if not opened and meta.get("error") in _ERROR_MESSAGES:
        result["message"] = _ERROR_MESSAGES[meta["error"]]
    return result


def session_status() -> dict:
    return {platform: _status(platform) for platform in PLATFORMS}


def open_session(platform, url=None) -> dict:
    """Only explicit UI/API invocation may start this visible independent window.

    Invalid platform/URL raises ValueError. No URL, PID or storage data is exposed.
    """
    platform = _platform(platform)
    url = _session_url(platform, url)
    with _LOCK:
        status = _status(platform)
        previous = _PROCESSES.get(platform)
        meta = _meta(platform)
        if status["open"]:
            return {**status, "message": "独立阅读窗口已打开"}
        if (previous is not None and previous.poll() is None
                and time() < float(meta.get("expires_at") or 0)):
            return {**status, "message": "独立阅读窗口正在启动"}
        started = time()
        instance = uuid4().hex
        meta = {"instance": instance, "started_at": started, "expires_at": started+TTL_SECONDS,
                "heartbeat_at": 0, "open": False, "error": None}
        _write_meta(platform, meta)
        options = {"stdin": subprocess.PIPE, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                   "env": _worker_environment(), "close_fds": True}
        if os.name == "nt":
            options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        process = None
        try:
            process = subprocess.Popen([_python(), str(Path(__file__).with_name("session_worker.py"))], **options)
            _PROCESSES[platform] = process
            payload = {"platform": platform, "url": url, "instance": instance,
                       "started_at": started, "expires_at": started+TTL_SECONDS}
            process.stdin.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            process.stdin.close()
        except (OSError, ValueError, subprocess.SubprocessError):
            if process is not None:
                try:
                    process.kill()
                except OSError:
                    pass
            meta["error"] = "launch_failed"
            _write_meta(platform, meta)
            raise RuntimeError(_ERROR_MESSAGES["launch_failed"]) from None
        return {**_status(platform), "message": "正在打开独立 Edge 阅读窗口；会话保存仅用于本机阅读"}


def filter_storage_state(platform, state):
    """Keep only this platform's cookie/localStorage origins; never log values."""
    _platform(platform)
    state = state if isinstance(state, dict) else {}
    cookies, origins = [], []
    cookie_input = state.get("cookies") if isinstance(state.get("cookies"), list) else []
    for cookie in cookie_input[:256]:
        if not isinstance(cookie, dict) or not _domain_allowed(platform, cookie.get("domain")):
            continue
        if not isinstance(cookie.get("name"), str) or not isinstance(cookie.get("value"), str):
            continue
        if len(cookie["name"]) > 1024 or len(cookie["value"]) > 16000 or not str(cookie.get("path", "")).startswith("/"):
            continue
        copy = {key: cookie[key] for key in ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite") if key in cookie}
        cookies.append(copy)
    origin_input = state.get("origins") if isinstance(state.get("origins"), list) else []
    for origin in origin_input[:32]:
        if not isinstance(origin, dict) or _url_platform(origin.get("origin")) != platform:
            continue
        try:
            parts = urlsplit(origin["origin"])
            if parts.path not in {"", "/"} or parts.query or parts.fragment:
                continue
        except (ValueError, TypeError):
            continue
        storage = []
        local_input = origin.get("localStorage") if isinstance(origin.get("localStorage"), list) else []
        for entry in local_input[:256]:
            if (isinstance(entry, dict) and isinstance(entry.get("name"), str) and isinstance(entry.get("value"), str)
                    and len(entry["name"]) <= 1024 and len(entry["value"]) <= 65536):
                storage.append({"name": entry["name"], "value": entry["value"]})
        storage.sort(key=lambda item: item["name"])
        origins.append({"origin": origin["origin"].rstrip("/"), "localStorage": storage})
    cookies.sort(key=lambda item: (item["domain"], item["path"], item["name"]))
    origins.sort(key=lambda item: item["origin"])
    return {"cookies": cookies, "origins": origins}


def save_snapshot(platform, state) -> bool:
    """Atomic write only when the filtered state changes. Return whether written."""
    payload = json.dumps(filter_storage_state(platform, state), ensure_ascii=False,
                         sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_STATE_BYTES:
        raise ValueError("会话状态超出本地保存限制")
    path = _directory(platform)/"state.json"
    try:
        if path.is_file() and path.stat().st_size == len(payload) and path.read_bytes() == payload:
            return False
    except OSError:
        pass
    _atomic_write(path, payload)
    return True


def load_snapshot(platform):
    path = _saved_path(platform)
    value = _read_json(path, MAX_STATE_BYTES) if path else None
    return filter_storage_state(platform, value) if value else None


def heartbeat(platform, instance, *, opened, error=None) -> bool:
    """Lease ownership prevents an expired helper from overwriting a newer one."""
    meta = _meta(platform)
    if meta.get("instance") != instance:
        return False
    meta.update(heartbeat_at=time(), open=bool(opened), error=error)
    _write_meta(platform, meta)
    return True
