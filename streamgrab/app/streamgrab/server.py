"""Local web server: serves the dashboard and the API used by the extension.

Security model
* Listens on 127.0.0.1 only.
* The Host header must be local (blocks DNS rebinding).
* Every API call except /api/ping needs the secret token. Web pages cannot read
  it; the extension picks it up when you open the dashboard.
* Requests coming from ordinary web origins are refused outright.
"""
import argparse
import hmac
import json
import os
import signal
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__, config
from .manager import Manager, probe
from .util import find_deno, find_ffmpeg, is_web_url

UI = Path(__file__).resolve().parent / "ui"
STATIC = {"/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
EXTENSION_SCHEMES = ("chrome-extension://", "moz-extension://")
MAX_BODY = 2 * 1024 * 1024


def open_folder(job_path, folder):
    """Show the download folder, highlighting the file when possible."""
    target = Path(job_path) if job_path and Path(job_path).exists() else None
    folder = target.parent if target else Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        if target:
            subprocess.Popen(f'explorer /select,"{target}"')
        else:
            os.startfile(folder)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(target)] if target else ["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


class Handler(BaseHTTPRequestHandler):
    server_version = "StreamGrab/" + __version__
    timeout = 30

    def log_message(self, *args):
        pass

    @property
    def port(self):
        return self.server.server_address[1]

    def _local_origins(self):
        return (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}")

    def _send(self, status, body=b"", content_type="application/json", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        origin = self.headers.get("Origin", "")
        if origin.startswith(EXTENSION_SCHEMES):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        if self.headers.get("Host") not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            return False
        origin = self.headers.get("Origin")
        return (not origin or origin == "null" or origin.startswith(EXTENSION_SCHEMES)
                or origin in self._local_origins())

    def _authorised(self):
        given = self.headers.get("X-StreamGrab-Token", "")
        return hmac.compare_digest(given.encode(), config.load()["token"].encode())

    def do_OPTIONS(self):
        if not self._allowed():
            return self._send(403, {"error": "Forbidden"})
        self._send(204, extra={"Access-Control-Allow-Methods": "GET, POST",
                               "Access-Control-Allow-Headers": "Content-Type, X-StreamGrab-Token"})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method):
        try:
            if not self._allowed():
                return self._send(403, {"error": "Forbidden"})
            path = urlsplit(self.path).path
            if method == "GET" and path == "/":
                page = (UI / "index.html").read_text(encoding="utf-8")
                page = page.replace("__TOKEN__", config.load()["token"])
                return self._send(200, page.encode(), "text/html", {
                    "X-Frame-Options": "DENY",
                    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'"})
            if method == "GET" and path in STATIC:
                name, mime = STATIC[path]
                return self._send(200, (UI / name).read_bytes(), mime)
            if method == "GET" and path == "/api/ping":
                return self._send(200, {"app": "StreamGrab", "version": __version__})
            if not path.startswith("/api/"):
                return self._send(404, {"error": "Not found"})
            if not self._authorised():
                return self._send(401, {"error": "Not paired. Open the StreamGrab dashboard once."})
            body = {}
            if method == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 <= length <= MAX_BODY:
                    return self._send(413, {"error": "Request too large"})
                if length:
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise ValueError("Expected a JSON object.")
            self._api(method, path, body)
        except (ValueError, TypeError) as e:
            self._send(400, {"error": str(e)})
        except KeyError:
            self._send(404, {"error": "That download no longer exists."})
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception as e:  # never drop a connection without an answer
            print("Server error:", repr(e), file=sys.stderr)
            self._send(500, {"error": str(e)})

    def _api(self, method, path, body):
        manager = self.server.manager
        parts = path.strip("/").split("/")[1:]
        from_dashboard = self.headers.get("Origin") in (None, *self._local_origins())
        if parts == ["downloads"] and method == "GET":
            return self._send(200, {"downloads": manager.list()})
        if parts == ["downloads"] and method == "POST":
            return self._send(201, manager.add(body))
        if len(parts) == 3 and parts[0] == "downloads" and method == "POST":
            manager.action(parts[1], parts[2])
            return self._send(200, {"ok": True})
        if parts == ["probe"] and method == "POST":
            url = str(body.get("url") or "")
            if not is_web_url(url):
                raise ValueError("Enter a full http:// or https:// address.")
            if not self.server.probe_slots.acquire(timeout=30):
                raise ValueError("Busy looking up other videos. Try again shortly.")
            try:
                return self._send(200, probe(url, body.get("headers"), body.get("cookies"),
                                             body.get("kind")))
            finally:
                self.server.probe_slots.release()
        if parts == ["settings"] and from_dashboard:
            cfg = config.update(body) if method == "POST" else config.load()
            if method == "POST":
                manager._schedule()
            return self._send(200, {**{k: cfg[k] for k in config.DEFAULTS},
                                    "ffmpeg": bool(find_ffmpeg()), "deno": bool(find_deno())})
        if parts == ["open-folder"] and method == "POST":
            job = manager.jobs.get(str(body.get("id")))
            open_folder(job and job.get("path"),
                        job["dest_dir"] if job else config.load()["download_dir"])
            return self._send(200, {"ok": True})
        self._send(404, {"error": "Not found"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR would let two copies share the port.
    allow_reuse_address = os.name != "nt"


def already_running(port):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=2) as r:
            return json.load(r).get("app") == "StreamGrab"
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(prog="streamgrab")
    parser.add_argument("--no-browser", action="store_true", help="do not open the dashboard")
    parser.add_argument("--port", type=int, default=config.DEFAULT_PORT,
                        help="for testing; the extension only talks to the default port")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = Server(("127.0.0.1", args.port), Handler)
    except OSError as e:
        if already_running(args.port):
            print("StreamGrab is already running:", url)
            if not args.no_browser:
                webbrowser.open(url)
            return
        sys.exit(f"Cannot use port {args.port}: {e}")
    server.manager = Manager()
    server.probe_slots = threading.BoundedSemaphore(3)

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    print(f"StreamGrab {__version__} is running.\nDashboard: {url}")
    print(f"Files are saved to: {config.load()['download_dir']}")
    print("Keep this window open. Press Ctrl+C to quit.")
    if not find_ffmpeg():
        print("Warning: ffmpeg was not found, so many videos cannot be merged.")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping; unfinished downloads can be resumed next time.")
    finally:
        server.manager.shutdown()
        server.server_close()
