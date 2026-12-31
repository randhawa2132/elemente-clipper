"""LOCAL PATCH (anomychat server): localhost-only CONNECT relay that reaches YouTube over IPv4.

YouTube bot-blocks this server's IPv6 address, so links are resolved over IPv4 and are only valid from that address.
ffmpeg has no "IPv4 only" option and prefers IPv6 (HTTP 403), so its YouTube inputs go through this relay instead.
It only accepts YouTube hosts on port 443, and TLS stays end to end between ffmpeg and YouTube.
"""
from __future__ import annotations

import socket
import socketserver
import threading

from .sources import _YT_HOSTS

_lock = threading.Lock()
_server = None


def _pump(src, dst):
    try:
        while True:
            b = src.recv(65536)
            if not b:
                break
            dst.sendall(b)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class _Handler(socketserver.StreamRequestHandler):
    timeout = 120
    rbufsize = 0  # unbuffered: never swallow bytes that belong to the tunnel

    def handle(self):
        try:
            parts = self.rfile.readline(4096).decode("latin-1").split()
            while self.rfile.readline(8192).strip():
                pass
            host, _, port = (parts[1] if len(parts) > 1 else "").rpartition(":")
            host = host.lower()
            if not parts or parts[0] != "CONNECT" or port != "443" or not any(
                    host == d or host.endswith("." + d) for d in _YT_HOSTS):
                self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            try:
                # sources.py resolves YouTube hosts to IPv4 only
                up = socket.create_connection((host, 443), timeout=20)
            except OSError:
                self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                return
            with up:
                up.settimeout(120)
                self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                t = threading.Thread(target=_pump, args=(self.connection, up), daemon=True)
                t.start()
                _pump(up, self.connection)
                t.join(5)
        except OSError:
            pass


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def proxy_url() -> str:
    """Start the relay on first use (a free 127.0.0.1 port, for the life of this process) and return its URL."""
    global _server
    with _lock:
        if _server is None:
            _server = _Server(("127.0.0.1", 0), _Handler)
            threading.Thread(target=_server.serve_forever, name="yt-ipv4-relay", daemon=True).start()
        return f"http://127.0.0.1:{_server.server_address[1]}"
