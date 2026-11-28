"""End-to-end tests: real app, real yt-dlp and ffmpeg, local media server.

Run from the project folder:  python tests/test_app.py   (needs ffmpeg on PATH or
imageio-ffmpeg installed).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
from streamgrab.util import find_ffmpeg, safe_name  # noqa: E402

FFMPEG = find_ffmpeg()
TMP = Path(tempfile.mkdtemp(prefix="sg-test-"))
MEDIA, HOME, OUT = TMP / "media", TMP / "home", TMP / "out"
PORT = 9714
PAUSE = {"delay": 0.0}
SEEN = []  # (path, referer, cookie)


class Media(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(MEDIA), **k)

    def log_message(self, *a):
        pass

    def do_GET(self):
        SEEN.append((self.path, self.headers.get("Referer"), self.headers.get("Cookie")))
        name = self.path.split("?")[0].lstrip("/")
        if name.startswith("protected/"):
            if self.headers.get("Referer") != "http://allowed.example/" or \
                    "session=ok" not in (self.headers.get("Cookie") or ""):
                return self.send_error(403)
            name = name[len("protected/"):]
        norange = name.startswith("norange/")
        name = name.removeprefix("norange/")
        f = MEDIA / name
        if not f.is_file():
            return self.send_error(404)
        data = f.read_bytes()
        start, end, status = 0, len(data) - 1, 200
        rng = self.headers.get("Range")
        if rng and not norange:
            a, b = rng.split("=")[1].split("-")
            start, end, status = int(a), min(int(b or end), end), 206
        self.send_response(status)
        self.send_header("Content-Type", self.guess_type(str(f)))
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        self.end_headers()
        try:
            for i in range(start, end + 1, 65536):
                self.wfile.write(data[i:min(i + 65536, end + 1)])
                time.sleep(PAUSE["delay"])
        except (BrokenPipeError, ConnectionError):
            pass


def ff(*args):
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", *args], check=True, cwd=MEDIA)


def make_media():
    for d in (MEDIA, MEDIA / "hls", MEDIA / "dash", HOME, OUT):
        d.mkdir(parents=True, exist_ok=True)
    src = ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=12",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=12"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "50",
           "-c:a", "aac", "-shortest"]
    ff(*src, *enc, "clip.mp4")
    (MEDIA / "big.bin").write_bytes(os.urandom(24 * 1024 * 1024))
    # Two-quality HLS with a master playlist.
    ff("-i", "clip.mp4", "-filter_complex", "[0:v]split=2[a][b];[b]scale=640:360[low]",
       "-map", "[a]", "-map", "0:a", "-map", "[low]", "-map", "0:a", "-c:v", "libx264",
       "-preset", "ultrafast", "-g", "50", "-c:a", "aac", "-b:v:0", "2M", "-b:v:1", "500k",
       "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod",
       "-master_pl_name", "master.m3u8", "-var_stream_map", "v:0,a:0 v:1,a:1",
       "-hls_segment_filename", "hls/v%v_%03d.ts", "hls/v%v.m3u8")
    # DASH with separate video and audio (needs merging).
    ff("-i", "clip.mp4", "-c", "copy", "-f", "dash", "-seg_duration", "2",
       "dash/manifest.mpd")
    (MEDIA / "page.html").write_text(
        '<html><head><title>Test page</title></head><body>'
        '<video src="clip.mp4" controls></video></body></html>')


def call(path, body=None, headers=None, token=True, port=PORT, method=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if token:
        h["X-StreamGrab-Token"] = json.loads((HOME / "config.json").read_text())["token"]
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=h, method=method,
                                 data=None if body is None else json.dumps(body).encode())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=120) as r:
            raw = r.read()
            return r.status, json.loads(raw) if "json" in r.headers["Content-Type"] else raw
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def job(job_id):
    return next((d for d in call("/api/downloads")[1]["downloads"] if d["id"] == job_id), None)


def wait(job_id, want=("completed", "error"), timeout=90):
    end = time.time() + timeout
    while time.time() < end:
        j = job(job_id)
        if j["status"] in want:
            return j
        time.sleep(0.2)
    raise AssertionError(f"timeout: {job(job_id)}")


def add(**kw):
    status, data = call("/api/downloads", kw)
    assert status == 201, data
    return data["id"]


def done(job_id):
    j = wait(job_id)
    assert j["status"] == "completed", j["error"]
    return Path(j["path"])


def streams(path):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    return r.stderr


def md5(p):
    return hashlib.md5(Path(p).read_bytes()).hexdigest()


results = []


def check(name):
    def wrap(fn):
        try:
            fn()
            results.append((name, True))
            print("PASS", name, flush=True)
        except Exception as e:
            results.append((name, False))
            print("FAIL", name, "->", repr(e)[:900], flush=True)
        finally:
            PAUSE["delay"] = 0.0
    return wrap


def start_app():
    env = {**os.environ, "STREAMGRAB_HOME": str(HOME), "NO_PROXY": "127.0.0.1,localhost",
           "no_proxy": "127.0.0.1,localhost"}
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        env.pop(k, None)
    p = subprocess.Popen([sys.executable, "-m", "streamgrab", "--no-browser", "--port", str(PORT)],
                         cwd=ROOT / "app", env=env)
    for _ in range(50):
        try:
            call("/api/ping", token=False)
            return p
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("app did not start")


def main():
    make_media()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Media)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    M = f"http://127.0.0.1:{srv.server_address[1]}"
    HOME.joinpath("config.json").write_text(json.dumps({"download_dir": str(OUT)}))
    app = start_app()

    @check("security: token, origin and host checks")
    def _():
        assert call("/api/downloads", token=False)[0] == 401
        assert call("/api/downloads", headers={"Origin": "https://evil.example"})[0] == 403
        assert call("/api/downloads", headers={"Host": "evil.example"})[0] == 403
        assert call("/", headers={"Host": f"rebind.example:{PORT}"}, token=False)[0] == 403
        ext = {"Origin": "chrome-extension://abc"}
        assert call("/api/downloads", headers=ext)[0] == 200
        assert call("/api/settings", headers=ext)[0] == 404, "extensions cannot change settings"
        assert call("/api/settings")[0] == 200
        for bad in ("file:///etc/passwd", "ftp://x/y", "-oX", ""):
            assert call("/api/downloads", {"url": bad})[0] == 400, bad
        assert call("/api/downloads", {"url": M, "quality": "1;rm"})[0] == 400

    @check("file names are made safe")
    def _():
        assert safe_name('../../a<b>:"c"|?*') .count("/") == 0
        assert safe_name("CON.mp4") == "_CON.mp4"
        assert safe_name("...") == "download"
        assert len(safe_name("é" * 400).encode()) <= 180

    @check("multi-connection file download is byte-exact")
    def _():
        SEEN.clear()
        p = done(add(url=f"{M}/big.bin", kind="file"))
        assert md5(p) == md5(MEDIA / "big.bin")
        assert len([s for s in SEEN if s[0] == "/big.bin"]) > 8

    @check("pause, restart app, resume: file stays byte-exact")
    def _():
        nonlocal app
        PAUSE["delay"] = 0.12
        i = add(url=f"{M}/big.bin", kind="file", title="resumed")
        end = time.time() + 30
        while (job(i)["percent"] or 0) < 15:
            assert time.time() < end, job(i)
            time.sleep(0.1)
        call(f"/api/downloads/{i}/pause", {})
        before = job(i)
        assert before["status"] == "paused"
        time.sleep(1.5)
        assert job(i)["status"] == "paused"
        app.terminate()
        app.wait(20)
        app = start_app()
        assert job(i)["status"] == "paused"
        state = json.loads((OUT / ".streamgrab-temp" / i / "file.state.json").read_text())
        saved = sum(state["done"])
        assert saved > 0
        PAUSE["delay"] = 0.0
        call(f"/api/downloads/{i}/resume", {})
        p = done(i)
        assert p.name == "resumed.bin", p
        assert md5(p) == md5(MEDIA / "big.bin")
        assert not (OUT / ".streamgrab-temp" / i).exists()

    @check("server without range support")
    def _():
        p = done(add(url=f"{M}/norange/big.bin", kind="file", title="norange"))
        assert md5(p) == md5(MEDIA / "big.bin")

    @check("probe lists HLS qualities")
    def _():
        status, r = call("/api/probe", {"url": f"{M}/hls/master.m3u8", "kind": "stream"})
        assert status == 200, r
        assert [q["height"] for q in r["qualities"]] == [720, 360], r

    @check("HLS best quality with page title")
    def _():
        p = done(add(url=f"{M}/hls/master.m3u8", kind="stream", title="My 100% Show: Ep/1"))
        info = streams(p)
        assert p.suffix == ".mp4" and "1280x720" in info and "Audio:" in info, (p, info)
        assert "Duration: 00:00:1" in info
        assert p.name == "My 100% Show Ep 1.mp4", p.name

    @check("HLS chosen quality (360p)")
    def _():
        p = done(add(url=f"{M}/hls/master.m3u8", kind="stream", quality="360", title="low"))
        assert "640x360" in streams(p)

    @check("same title twice does not overwrite or skip")
    def _():
        a = done(add(url=f"{M}/hls/master.m3u8", kind="stream", quality="360", title="twice"))
        b = done(add(url=f"{M}/hls/master.m3u8", kind="stream", quality="720", title="twice"))
        assert a != b and "1280x720" in streams(b), (a, b)

    @check("DASH video+audio merged into one file")
    def _():
        p = done(add(url=f"{M}/dash/manifest.mpd", kind="stream", title="dash"))
        info = streams(p)
        assert "Video:" in info and "Audio:" in info, info

    @check("audio only to MP3")
    def _():
        p = done(add(url=f"{M}/hls/master.m3u8", kind="stream", quality="audio", title="song"))
        assert p.suffix == ".mp3" and "Audio: mp3" in streams(p), p

    @check("web page link finds the embedded video")
    def _():
        p = done(add(url=f"{M}/page.html", kind="page"))
        assert "1280x720" in streams(p), p

    @check("referer + cookies reach protected file and stream; cookies not saved")
    def _():
        auth = {"headers": {"Referer": "http://allowed.example/", "Authorization": "x"},
                "cookies": [{"domain": "127.0.0.1", "name": "session", "value": "ok",
                             "path": "/", "secure": False}]}
        bad = wait(add(url=f"{M}/protected/clip.mp4", kind="file", title="denied"))
        assert bad["status"] == "error" and "403" in bad["error"], bad
        p = done(add(url=f"{M}/protected/clip.mp4", kind="file", title="allowed", **auth))
        assert md5(p) == md5(MEDIA / "clip.mp4")
        done(add(url=f"{M}/protected/hls/master.m3u8", kind="stream", title="allowed2", **auth))
        time.sleep(1.5)
        saved = (HOME / "downloads.json").read_text()
        assert '"cookies"' not in saved
        assert not list(Path(tempfile.gettempdir()).glob("streamgrab-*.cookies"))

    @check("pause and resume a stream")
    def _():
        PAUSE["delay"] = 0.8
        i = add(url=f"{M}/hls/master.m3u8", kind="stream", title="paused-stream")
        time.sleep(4)
        call(f"/api/downloads/{i}/pause", {})
        assert job(i)["status"] == "paused", job(i)
        n = len(SEEN)
        time.sleep(2)
        assert len(SEEN) == n, "worker still requesting after pause"
        PAUSE["delay"] = 0.0
        call(f"/api/downloads/{i}/resume", {})
        info = streams(done(i))
        assert "Duration: 00:00:1" in info, info

    @check("delete removes partial files")
    def _():
        PAUSE["delay"] = 0.05
        i = add(url=f"{M}/big.bin", kind="file", title="deleted")
        time.sleep(2)
        call(f"/api/downloads/{i}/remove", {})
        assert job(i) is None
        assert not (OUT / ".streamgrab-temp" / i).exists()
        assert not (OUT / "deleted.bin").exists()

    @check("clear errors for a missing file and a page with no video")
    def _():
        (MEDIA / "empty.html").write_text("<html><body>nothing</body></html>")
        a = wait(add(url=f"{M}/nothing.mp4"))
        b = wait(add(url=f"{M}/empty.html"))
        assert "404" in a["error"], a
        assert "No downloadable video" in b["error"], b

    @check("DRM playlist is refused")
    def _():
        (MEDIA / "drm.m3u8").write_text(
            "#EXTM3U\n#EXT-X-VERSION:5\n#EXT-X-TARGETDURATION:2\n"
            '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://key",KEYFORMAT="com.apple.streamingkeydelivery"\n'
            "#EXTINF:2,\nhls/v0_000.ts\n#EXT-X-ENDLIST\n")
        j = wait(add(url=f"{M}/drm.m3u8", kind="stream", title="drm"))
        assert j["status"] == "error" and "DRM" in j["error"], j

    app.terminate()
    app.wait(20)
    srv.shutdown()
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    if not failed:
        shutil.rmtree(TMP, ignore_errors=True)
    else:
        print("Files kept in", TMP)
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
