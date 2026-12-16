"""Petit serveur local (127.0.0.1 uniquement) pour l'interface.

- sert les fichiers de app/ui ;
- /proxy?u=<url> : recupere une image / un audio du CDN Instagram. Le CDN
  refuse d'etre affiche directement par une autre page (en-tete
  Cross-Origin-Resource-Policy), d'ou ce relais. Seuls les domaines du CDN
  sont autorises, et un jeton aleatoire empeche les autres pages web
  ouvertes sur le PC de s'en servir.
"""
import logging
import secrets
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests

log = logging.getLogger("chat.server")

UI_DIR = Path(__file__).resolve().parent / "ui"
ALLOWED_HOSTS = (".cdninstagram.com", ".fbcdn.net", ".giphy.com")
MAX_ITEM = 15 * 1024 * 1024        # taille max d'un fichier relaye
CACHE_BUDGET = 80 * 1024 * 1024    # memoire max du cache
# Types fixes : sous Windows, mimetypes lit le registre, qui annonce parfois
# .js en text/plain (le navigateur refuserait alors le script).
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


class _Cache:
    def __init__(self, budget: int):
        self._items = OrderedDict()
        self._size = 0
        self._budget = budget
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            item = self._items.get(key)
            if item:
                self._items.move_to_end(key)
            return item

    def put(self, key, ctype: str, body: bytes):
        with self._lock:
            if key in self._items:
                return
            self._items[key] = (ctype, body)
            self._size += len(body)
            while self._size > self._budget and self._items:
                _, (_, old) = self._items.popitem(last=False)
                self._size -= len(old)


def _allowed(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host.endswith(h) for h in ALLOWED_HOSTS)


class UiServer:
    def __init__(self):
        self.token = secrets.token_urlsafe(18)
        self._cache = _Cache(CACHE_BUDGET)
        self._http = requests.Session()
        self._http.headers["User-Agent"] = USER_AGENT
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):     # pas de bruit dans la console
                pass

            def do_GET(self):
                parts = urlsplit(self.path)
                if parts.path == "/proxy":
                    server._proxy(self, parse_qs(parts.query))
                else:
                    server._static(self, parts.path)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, daemon=True, name="ui-server").start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/index.html?k={self.token}"

    def shutdown(self):
        self._httpd.shutdown()

    # ------------------------------------------------------------------

    @staticmethod
    def _send(h, code: int, ctype: str, body: bytes, cache: str = "no-store"):
        h.send_response(code)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.send_header("Cache-Control", cache)
        h.send_header("X-Content-Type-Options", "nosniff")
        h.end_headers()
        h.wfile.write(body)

    def _static(self, h, path: str):
        name = path.lstrip("/") or "index.html"
        target = (UI_DIR / name).resolve()
        if (UI_DIR not in target.parents or target.suffix not in STATIC_TYPES
                or not target.is_file()):
            return self._send(h, 404, "text/plain; charset=utf-8", b"introuvable")
        self._send(h, 200, STATIC_TYPES[target.suffix], target.read_bytes())

    def _proxy(self, h, qs: dict):
        if qs.get("k", [""])[0] != self.token:
            return self._send(h, 403, "text/plain; charset=utf-8", b"interdit")
        url = qs.get("u", [""])[0]
        if not _allowed(url):
            return self._send(h, 400, "text/plain; charset=utf-8", b"domaine non autorise")

        cached = self._cache.get(url)
        if cached:
            ctype, body = cached
            return self._send(h, 200, ctype, body, "private, max-age=86400")
        try:
            with self._http.get(url, timeout=20, stream=True) as r:
                if r.status_code != 200 or not _allowed(r.url):
                    return self._send(h, 502, "text/plain; charset=utf-8", b"erreur CDN")
                ctype = r.headers.get("Content-Type", "application/octet-stream")
                if not ctype.startswith(("image/", "audio/", "video/")):
                    return self._send(h, 415, "text/plain; charset=utf-8", b"type refuse")
                chunks, size = [], 0
                for chunk in r.iter_content(64 * 1024):
                    size += len(chunk)
                    if size > MAX_ITEM:
                        return self._send(h, 413, "text/plain; charset=utf-8", b"trop gros")
                    chunks.append(chunk)
                body = b"".join(chunks)
        except requests.RequestException:
            return self._send(h, 504, "text/plain; charset=utf-8", b"CDN injoignable")
        self._cache.put(url, ctype, body)
        try:
            self._send(h, 200, ctype, body, "private, max-age=86400")
        except (BrokenPipeError, ConnectionResetError):
            pass
