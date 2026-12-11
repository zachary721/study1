"""Public-only forward proxy: preserve browser TLS, cookies and redirects.

Every connection is resolved and pinned to a checked public address. The proxy
does not decrypt HTTPS or retain request/response bodies or credentials.
"""
from __future__ import annotations

import select
import socket
import socketserver
import threading
from time import monotonic
from urllib.parse import urlsplit, urlunsplit

from .webpages import PageError, normalize_url, resolve_public


class PublicProxy:
    def __init__(self, deadline, *, max_bytes=40_000_000, max_connections=14):
        self.deadline = deadline
        self.max_bytes = max_bytes
        self.received = 0
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(max_connections)
        self.closed = threading.Event()

    def __enter__(self):
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                if not owner.slots.acquire(timeout=.5):
                    return
                try:
                    owner.handle(self.request)
                finally:
                    owner.slots.release()

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": .05}, daemon=True)
        self.thread.start()
        return "http://127.0.0.1:" + str(self.server.server_address[1])

    def __exit__(self, *args):
        self.closed.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)

    def connect(self, url):
        url, addresses = resolve_public(url)
        parts = urlsplit(url)
        for address in addresses:
            remaining = self.deadline-monotonic()
            if remaining <= 0 or self.closed.is_set():
                break
            try:
                return socket.create_connection((address, parts.port or (443 if parts.scheme == "https" else 80)),
                                                timeout=min(3, remaining))
            except OSError:
                continue
        raise PageError("无法连接公开网页")

    def handle(self, client):
        upstream = None
        try:
            client.settimeout(min(8, max(.1, self.deadline-monotonic())))
            data = bytearray()
            while b"\r\n\r\n" not in data:
                part = client.recv(4096)
                if not part or len(data)+len(part)>32768:
                    return
                data.extend(part)
            header, extra = bytes(data).split(b"\r\n\r\n", 1)
            lines = header.decode("latin-1").split("\r\n")
            method, target, version = lines[0].split(" ", 2)
            if method == "CONNECT":
                url = normalize_url("https://" + target + "/")
                upstream = self.connect(url)
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if extra:
                    upstream.sendall(extra)
            elif method in {"GET", "HEAD", "OPTIONS", "POST"}:
                url = normalize_url(target)
                parts = urlsplit(url)
                if parts.scheme != "http":
                    raise PageError("HTTPS requires CONNECT")
                upstream = self.connect(url)
                path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
                forwarded = [f"{method} {path} {version}", "Host: " + parts.netloc]
                for line in lines[1:]:
                    if line.partition(":")[0].lower() not in {"host", "proxy-authorization", "proxy-connection", "connection"}:
                        forwarded.append(line)
                forwarded.append("Connection: close")
                upstream.sendall(("\r\n".join(forwarded)+"\r\n\r\n").encode("latin-1")+extra)
            else:
                raise PageError("Unsupported proxy method")
            self.tunnel(client, upstream)
        except (OSError, ValueError, PageError):
            try:
                client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
        finally:
            if upstream:
                upstream.close()

    def tunnel(self, client, upstream):
        last = monotonic()
        while not self.closed.is_set() and monotonic()<self.deadline and monotonic()-last<20:
            with self.lock:
                if self.received >= self.max_bytes:
                    return
            ready, _, _ = select.select([client, upstream], [], [], .3)
            for source in ready:
                content = source.recv(32768)
                if not content:
                    return
                with self.lock:
                    self.received += len(content)
                    if self.received>self.max_bytes:
                        return
                (upstream if source is client else client).sendall(content)
                last = monotonic()
