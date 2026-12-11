"""Public-only proxy tests with local sockets and mocked destination resolution."""
from contextlib import contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import socketserver
import threading
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from travelai.adapters import public_proxy
from travelai.adapters.webpages import PageError


@contextmanager
def serving(server):
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
    thread.start()
    try:
        yield server.server_address
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class PublicProxyTests(unittest.TestCase):
    def test_connection_pins_checked_addresses_and_tries_next_public_ip(self):
        expected = Mock()
        proxy = public_proxy.PublicProxy(monotonic() + 5)
        with patch.object(public_proxy, "resolve_public", return_value=(
            "https://public.example/resource", ("93.184.216.34", "93.184.216.35")
        )) as resolve, patch.object(public_proxy.socket, "create_connection", side_effect=[OSError(), expected]) as connect:
            self.assertIs(proxy.connect("https://public.example/resource"), expected)
        resolve.assert_called_once_with("https://public.example/resource")
        self.assertEqual([call.args[0] for call in connect.call_args_list],
                         [("93.184.216.34", 443), ("93.184.216.35", 443)])

    def test_private_address_or_mixed_public_private_dns_never_connects(self):
        proxy = public_proxy.PublicProxy(monotonic() + 5)
        with patch.object(public_proxy.socket, "create_connection") as connect:
            with self.assertRaises(PageError):
                proxy.connect("http://127.0.0.1/")
            addresses = [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443))
                for address in ("93.184.216.34", "10.0.0.7")
            ]
            with patch.object(public_proxy.socket, "getaddrinfo", return_value=addresses):
                with self.assertRaises(PageError):
                    proxy.connect("https://public.example/")
            connect.assert_not_called()

    def test_connect_forwards_binary_tls_records_without_rewriting(self):
        payload = b"\x16\x03\x01\x00\x13client-hello\x00\xff\x80\r\n"
        seen = []

        class Echo(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(2)
                data = bytearray()
                while len(data) < len(payload):
                    block = self.request.recv(len(payload) - len(data))
                    if not block:
                        break
                    data.extend(block)
                seen.append(bytes(data))
                self.request.sendall(b"\x16\x03\x03" + bytes(data))

        real_connect = socket.create_connection
        with serving(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Echo)) as fixture:
            def connect(address, **kwargs):
                self.assertEqual(address, ("93.184.216.34", 443))
                return real_connect(fixture, **kwargs)

            with patch.object(public_proxy, "resolve_public", return_value=(
                "https://public.example:443/", ("93.184.216.34",)
            )), patch.object(public_proxy.socket, "create_connection", side_effect=connect):
                with public_proxy.PublicProxy(monotonic() + 5) as address:
                    port = int(address.rsplit(":", 1)[1])
                    with real_connect(("127.0.0.1", port), timeout=2) as client:
                        # Include early tunnel bytes in the CONNECT packet as browsers may do.
                        client.sendall(b"CONNECT public.example:443 HTTP/1.1\r\nHost: public.example:443\r\n\r\n" + payload)
                        received = bytearray()
                        while b"\r\n\r\n" not in received:
                            received.extend(client.recv(4096))
                        headers, data = bytes(received).split(b"\r\n\r\n", 1)
                        self.assertIn(b"200 Connection Established", headers)
                        expected = b"\x16\x03\x03" + payload
                        while len(data) < len(expected):
                            block = client.recv(4096)
                            if not block:
                                break
                            data += block
                        self.assertEqual(data, expected)
        self.assertEqual(seen, [payload])

    def test_http_preserves_cookie_headers_and_rejects_private_redirect_target(self):
        seen = []

        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, dict(self.headers)))
                self.send_response(302)
                self.send_header("Set-Cookie", "fixture_session=one; Path=/; HttpOnly")
                self.send_header("Location", "http://127.0.0.1/private")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        real_connect = socket.create_connection
        real_resolve = public_proxy.resolve_public
        with serving(ThreadingHTTPServer(("127.0.0.1", 0), Page)) as fixture:
            def resolve(url):
                if url == "http://public.example/list?source=share":
                    return url, ("93.184.216.34",)
                return real_resolve(url)

            def connect(address, *args, **kwargs):
                if address == ("93.184.216.34", 80):
                    address = fixture
                return real_connect(address, *args, **kwargs)

            with patch.object(public_proxy, "resolve_public", side_effect=resolve), patch.object(
                public_proxy.socket, "create_connection", side_effect=connect
            ):
                with public_proxy.PublicProxy(monotonic() + 5) as address:
                    port = int(address.rsplit(":", 1)[1])
                    client = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    client.request("GET", "http://public.example/list?source=share", headers={
                        "Cookie": "fixture_session=old", "Referer": "http://public.example/home",
                        "X-Fixture": "preserved", "Proxy-Authorization": "do-not-forward",
                    })
                    response = client.getresponse()
                    self.assertEqual(response.status, 302)
                    self.assertEqual(response.getheader("Set-Cookie"), "fixture_session=one; Path=/; HttpOnly")
                    redirect = response.getheader("Location")
                    response.read()
                    client.close()
                    client = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    client.request("GET", redirect)
                    response = client.getresponse()
                    self.assertEqual(response.status, 403)
                    response.read()
                    client.close()
        self.assertEqual(len(seen), 1)
        path, headers = seen[0]
        self.assertEqual(path, "/list?source=share")
        self.assertEqual(headers["Host"], "public.example")
        self.assertEqual(headers["Cookie"], "fixture_session=old")
        self.assertEqual(headers["Referer"], "http://public.example/home")
        self.assertEqual(headers["X-Fixture"], "preserved")
        self.assertNotIn("Proxy-Authorization", headers)


if __name__ == "__main__":
    unittest.main()
