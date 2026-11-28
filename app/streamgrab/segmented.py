"""Multi-connection, resumable downloader for ordinary files (the IDM-style part).

The file is cut into chunks which several connections fetch in parallel. Progress
per chunk is saved to disk, so a paused or interrupted download carries on from
where it stopped.
"""
import mimetypes
import queue
import re
import threading
import time
from email.message import Message
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests

from .config import read_json, write_json
from .util import safe_name, unique_path

BLOCK = 64 * 1024
RETRIES = 6
TIMEOUT = (15, 45)
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/141.0 Safari/537.36")
MIME_EXT = {"video/mp4": ".mp4", "video/webm": ".webm", "audio/mpeg": ".mp3",
            "audio/mp4": ".m4a", "video/x-matroska": ".mkv", "video/quicktime": ".mov"}


class NotAFile(Exception):
    """The URL returned a web page or a streaming manifest instead of a file."""


class DownloadError(Exception):
    pass


def _session(headers, cookiefile):
    s = requests.Session()
    s.headers.update({"User-Agent": DEFAULT_UA, **headers, "Accept-Encoding": "identity"})
    if cookiefile:
        jar = MozillaCookieJar(cookiefile)
        jar.load(ignore_discard=True, ignore_expires=True)
        for c in jar:
            if c.expires == 0:
                c.expires = None
        s.cookies.update(jar)
    return s


def _filename(response, title):
    msg = Message()
    msg["content-disposition"] = response.headers.get("content-disposition", "")
    from_header = msg.get_filename()
    from_url = unquote(urlsplit(response.url).path.rsplit("/", 1)[-1])
    mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
    ext = (Path(from_header or "").suffix or Path(from_url).suffix
           or MIME_EXT.get(mime) or mimetypes.guess_extension(mime) or "")
    if title:
        title = safe_name(title)
        return title if title.lower().endswith(ext.lower()) else safe_name(title + ext)
    name = from_header or from_url or "download"
    if not Path(name).suffix:
        name += ext
    return safe_name(name)


def _probe(session, url):
    r = session.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=TIMEOUT)
    try:
        if r.status_code == 416:  # empty file
            r = session.get(url, stream=True, timeout=TIMEOUT)
        if r.status_code >= 400:
            hint = (" The site refused access. Try again from the extension with "
                    "'Use my site login' turned on." if r.status_code in (401, 403) else "")
            raise DownloadError(f"Server answered {r.status_code}.{hint}")
        mime = r.headers.get("content-type", "").lower()
        path = urlsplit(r.url).path.lower()
        if ("text/html" in mime or "mpegurl" in mime or "dash+xml" in mime
                or path.endswith((".m3u8", ".mpd"))):
            raise NotAFile()
        size, ranged = None, False
        m = re.match(r"bytes 0-0/(\d+)", r.headers.get("content-range", ""))
        if r.status_code == 206 and m:
            size, ranged = int(m.group(1)), True
        elif r.status_code == 200 and r.headers.get("content-length", "").isdigit():
            size = int(r.headers["content-length"])
        return r, size, ranged
    finally:
        r.close()


class _Meter:
    def __init__(self, report, total, done):
        self.report, self.total, self.done = report, total, done
        self.samples = [(time.monotonic(), done)]
        self.last = 0

    def tick(self, done, connections, force=False):
        now = time.monotonic()
        if not force and now - self.last < 0.4:
            return
        self.last = now
        self.samples.append((now, done))
        while len(self.samples) > 2 and now - self.samples[0][0] > 5:
            self.samples.pop(0)
        t0, d0 = self.samples[0]
        speed = max(0, done - d0) / (now - t0) if now > t0 else 0
        self.report(downloaded=done, total=self.total, speed=speed,
                    eta=(self.total - done) / speed if speed and self.total else None,
                    percent=done * 100 / self.total if self.total else None,
                    note=f"{connections} connection{'s' if connections != 1 else ''}")


def download(url, dest_dir, temp_dir, *, headers=None, cookiefile=None, title=None,
             connections=8, report=lambda **_: None, min_chunk=1024 * 1024):
    """Download `url` into `dest_dir` and return the final path."""
    headers = headers or {}
    temp_dir = Path(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)
    session = _session(headers, cookiefile)
    response, size, ranged = _probe(session, url)
    part = temp_dir / "file.part"
    state_file = temp_dir / "file.state.json"
    state = read_json(state_file, None)
    # The name is fixed on the first run so that resuming keeps it.
    name = (state or {}).get("name") or _filename(response, title)
    report(filename=name)

    if ranged and size:
        _ranged(url, headers, cookiefile, response, size, name, part, state_file, state,
                connections, report, min_chunk)
    else:
        write_json(state_file, {"name": name})
        _single(session, url, size, part, report)

    final = unique_path(Path(dest_dir) / name)
    final.parent.mkdir(parents=True, exist_ok=True)
    part.replace(final)
    state_file.unlink(missing_ok=True)
    return final


def _ranged(url, headers, cookiefile, response, size, name, part, state_file, state,
            connections, report, min_chunk):
    etag = response.headers.get("etag")
    modified = response.headers.get("last-modified")
    usable = (state and part.exists() and state.get("size") == size
              and state.get("etag") == etag and state.get("modified") == modified
              and part.stat().st_size == size)
    if not usable:
        chunk = min(16 * min_chunk, max(min_chunk, size // (connections * 8)))
        state = {"name": name, "size": size, "etag": etag, "modified": modified,
                 "chunk": chunk, "done": [0] * ((size + chunk - 1) // chunk)}
        with open(part, "wb") as f:
            f.truncate(size)
        write_json(state_file, state)
    chunk, done = state["chunk"], state["done"]

    def length(i):
        return min(chunk, size - i * chunk)

    todo = queue.Queue()
    for i in range(len(done)):
        if done[i] < length(i):
            todo.put(i)
    stop = threading.Event()
    errors = []
    active = [0]
    guard = threading.Lock()

    def fetch():
        session = _session(headers, cookiefile)
        with guard:
            active[0] += 1
        try:
            with open(part, "r+b", buffering=0) as f:
                while not stop.is_set():
                    try:
                        i = todo.get_nowait()
                    except queue.Empty:
                        return
                    failures = 0
                    while done[i] < length(i) and not stop.is_set():
                        before = done[i]
                        try:
                            start = i * chunk + done[i]
                            end = i * chunk + length(i) - 1
                            with session.get(url, headers={"Range": f"bytes={start}-{end}"},
                                             stream=True, timeout=TIMEOUT) as r:
                                got = r.headers.get("content-range", "")
                                if (r.status_code != 206 or not got.startswith(f"bytes {start}-")
                                        or not got.endswith((f"/{size}", "/*"))):
                                    raise DownloadError(f"Server answered {r.status_code} "
                                                        "to a partial request")
                                f.seek(start)
                                for data in r.iter_content(BLOCK):
                                    data = data[:length(i) - done[i]]
                                    view = memoryview(data)
                                    while view:
                                        view = view[f.write(view):]
                                    done[i] += len(data)
                                    if stop.is_set() or done[i] >= length(i):
                                        break
                        except (requests.RequestException, DownloadError, OSError) as e:
                            if done[i] > before:
                                failures = 0
                            failures += 1
                            if failures >= RETRIES:
                                # Some servers limit connections. Give the chunk back and
                                # let the remaining connections finish it.
                                todo.put(i)
                                errors.append(str(e))
                                return
                            stop.wait(min(2 ** failures * 0.5, 10))
                        else:
                            if done[i] == before:
                                failures += 1
                                if failures >= RETRIES:
                                    errors.append("Server sent no data")
                                    todo.put(i)
                                    return
                                stop.wait(1)
        except OSError as e:
            errors.append(str(e))
        finally:
            with guard:
                active[0] -= 1

    meter = _Meter(report, size, sum(done))
    threads = [threading.Thread(target=fetch, daemon=True)
               for _ in range(min(connections, max(1, todo.qsize())))]
    for t in threads:
        t.start()
    saved = time.monotonic()
    try:
        while any(t.is_alive() for t in threads):
            time.sleep(0.1)
            meter.tick(sum(done), active[0])
            if time.monotonic() - saved > 0.4:
                write_json(state_file, state)
                saved = time.monotonic()
        # Last resort: one connection for whatever the others could not finish.
        if sum(done) < size:
            errors.clear()
            last = threading.Thread(target=fetch, daemon=True)
            last.start()
            while last.is_alive():
                time.sleep(0.1)
                meter.tick(sum(done), 1)
    finally:
        stop.set()
        write_json(state_file, state)
    if sum(done) != size:
        raise DownloadError(errors[-1] if errors else "Download incomplete")
    meter.tick(size, 0, force=True)


def _single(session, url, size, part, report):
    """Server does not support partial requests: one connection, no resume."""
    meter = _Meter(report, size, 0)
    got = 0
    with session.get(url, stream=True, timeout=TIMEOUT) as r:
        if r.status_code >= 400:
            raise DownloadError(f"Server answered {r.status_code}.")
        with open(part, "wb") as f:
            for data in r.iter_content(BLOCK):
                f.write(data)
                got += len(data)
                meter.tick(got, 1)
    if size is not None and got != size:
        raise DownloadError(f"Connection closed early ({got} of {size} bytes).")
    meter.tick(got, 1, force=True)
