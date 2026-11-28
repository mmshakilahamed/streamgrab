"""Runs one probe or one download in its own process.

The job arrives as one JSON line on stdin; events leave as prefixed JSON lines on
stdout. Running separately means pause and cancel can simply end the process
(partial files stay on disk for resuming).
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from .util import find_deno, find_ffmpeg

PREFIX = "@@SG "
DIRECT_EXT = (".mp4", ".webm", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".m4v", ".mp3",
              ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".zip", ".rar", ".7z",
              ".gz", ".xz", ".iso", ".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm",
              ".apk", ".pdf", ".epub", ".bin")
_out = sys.stdout
_out_lock = threading.Lock()


def emit(event, **data):
    with _out_lock:
        _out.write(PREFIX + json.dumps({"event": event, **data}, default=str) + "\n")
        _out.flush()


class Logger:
    def __init__(self):
        self.last_error = None

    def debug(self, message):
        pass

    info = debug

    def warning(self, message):
        print("warning:", message, file=sys.stderr)

    def error(self, message):
        self.last_error = message
        print(message, file=sys.stderr)


def friendly_error(message):
    message = re.sub(r"\x1b\[[0-9;]*m", "", str(message)).replace("ERROR: ", "").strip()
    low = message.lower()
    if "drm" in low:
        return ("This video is protected with DRM. StreamGrab does not remove copy "
                "protection, so it cannot be downloaded.")
    if "unsupported url" in low:
        return ("No downloadable video was found at this address. Play the video in your "
                "browser and pick the detected stream from the extension.")
    if "403" in low or "401" in low or "sign in" in low or "log in" in low or "login" in low:
        return (message[:400] + "  Tip: turn on 'Use my site login' in the extension and "
                "add the download again.")
    return message[:600] or "Download failed."


def ydl_options(job, logger):
    opts = {
        "logger": logger,
        "quiet": True,
        "no_color": True,
        "noprogress": True,
        "noplaylist": True,
        "playlist_items": "1",
        "retries": 10,
        "fragment_retries": 10,
        "socket_timeout": 30,
        "extractor_args": {"generic": {"impersonate": [""]}},
        # A missing piece of a stream should fail loudly, not leave a gap in the video.
        "skip_unavailable_fragments": False,
    }
    headers = dict(job.get("headers") or {})
    if job.get("kind") != "stream":
        # Site extractors set their own Referer/Origin; overriding them breaks sites.
        headers = {k: v for k, v in headers.items() if k == "User-Agent"}
    if headers:
        opts["http_headers"] = headers
    if job.get("cookiefile"):
        opts["cookiefile"] = job["cookiefile"]
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg
    deno = find_deno()
    if deno:
        opts["js_runtimes"] = {"deno": {"path": deno}}
    return opts


def first_entry(info):
    """Pages with several videos come back as a list; use the first one."""
    count = 1
    while info and info.get("_type") in ("playlist", "multi_video"):
        entries = [e for e in info.get("entries") or [] if e]
        if not entries:
            raise RuntimeError("No video was found on this page.")
        count = max(count, info.get("playlist_count") or len(entries))
        info = entries[0]
    return info, count


def probe(job):
    import yt_dlp

    logger = Logger()
    with yt_dlp.YoutubeDL(ydl_options(job, logger)) as ydl:
        info, count = first_entry(ydl.extract_info(job["url"], download=False))
    formats = info.get("formats") or [info]
    duration = info.get("duration")
    heights = {}
    for f in formats:
        if f.get("has_drm") or f.get("vcodec") == "none" or not f.get("height"):
            continue
        size = f.get("filesize") or f.get("filesize_approx")
        if not size and f.get("tbr") and duration:
            size = f["tbr"] * 125 * duration
        heights[f["height"]] = max(heights.get(f["height"], 0), int(size or 0))
    emit("probed", result={
        "title": info.get("title"),
        "duration": duration,
        "is_live": bool(info.get("is_live")),
        "videos_on_page": count,
        "qualities": [{"height": h, "size": s or None}
                      for h, s in sorted(heights.items(), reverse=True)],
    })


def run_ytdlp(job):
    import yt_dlp

    logger = Logger()
    quality = job.get("quality") or "best"
    final = []
    last = [0.0]
    titled = [False]

    def progress(d):
        now = time.monotonic()
        if d["status"] == "downloading" and now - last[0] < 0.4:
            return
        last[0] = now
        done = d.get("downloaded_bytes") or 0
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        index, count = d.get("fragment_index"), d.get("fragment_count")
        if d.get("total_bytes"):
            percent = done * 100 / total
        elif count:
            percent = (index or 0) * 100 / count
        else:
            percent = done * 100 / total if total else None
        info = d.get("info_dict") or {}
        if not titled[0] and info.get("title"):
            titled[0] = True
            emit("meta", title=info["title"])
        stage = ""
        if info.get("vcodec") == "none":
            stage = "audio track"
        elif info.get("acodec") == "none":
            stage = "video track"
        if d["status"] == "finished":
            percent = 100
        emit("progress", downloaded=done, total=total, speed=d.get("speed"),
             eta=d.get("eta"), percent=min(percent, 100) if percent is not None else None,
             note=stage)

    def postprocess(d):
        if d["status"] == "started" and d.get("postprocessor") != "MoveFiles":
            emit("processing", note="Merging / converting")

    dest = job["dest_dir"]
    if job.get("filename"):
        template = job["filename"].replace("%", "%%") + ".%(ext)s"
    else:
        template = "%(title).90B [%(id).30B]%(height& {}p|)s.%(ext)s"
    opts = ydl_options(job, logger)
    opts.update({
        "paths": {"home": dest, "temp": job["temp_dir"]},
        "outtmpl": {"default": template},
        "windowsfilenames": True,
        "continuedl": True,
        "concurrent_fragment_downloads": job.get("connections", 8),
        "progress_hooks": [progress],
        "postprocessor_hooks": [postprocess],
        "post_hooks": [final.append],
    })
    if quality == "audio":
        opts["format"] = "ba/b"
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                   "preferredquality": "0"}]
        if not job.get("filename"):
            opts["outtmpl"] = {"default": "%(title).90B [%(id).30B].%(ext)s"}
    else:
        opts["format"] = "bv*+ba/b"
        sort = []
        if str(quality).isdigit():
            sort.append(f"res:{int(quality)}")
        elif job.get("prefer_mp4"):
            sort.append("res")
        if job.get("prefer_mp4"):
            sort += ["vcodec:h264", "acodec:m4a"]
            opts["merge_output_format"] = "mp4/mkv"
        if sort:
            opts["format_sort"] = sort

    live = []

    def reject_live(info, *, incomplete=False):
        if info.get("is_live"):
            live.append(True)
            return "live broadcast"
        return None

    opts["match_filter"] = reject_live
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(job["url"], download=True)
    if live:
        raise RuntimeError("This is a live broadcast. Download it after it has ended.")
    if not final or not os.path.exists(final[-1]):
        raise RuntimeError(logger.last_error or "The download produced no file.")
    return final[-1]


def run_direct(job):
    from . import segmented

    def report(**data):
        if "filename" in data:
            emit("meta", title=data["filename"])
        else:
            emit("progress", **data)

    return str(segmented.download(
        job["url"], job["dest_dir"], job["temp_dir"], headers=job.get("headers"),
        cookiefile=job.get("cookiefile"), title=job.get("filename"),
        connections=job.get("connections", 8), report=report))


def run_download(job):
    from . import segmented

    kind = job.get("kind", "auto")
    direct = kind == "file" or (
        kind == "auto" and urlsplit(job["url"]).path.lower().endswith(DIRECT_EXT))
    if direct and job.get("quality") != "audio":
        try:
            return run_direct(job)
        except segmented.NotAFile:
            pass  # it was a page or a stream after all
    return run_ytdlp(job)


def _watch_parent(pipe):
    """If the main app goes away, stop this download and any ffmpeg it started."""
    pipe.read()
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(os.getpid())],
                       capture_output=True)
    elif os.getpgrp() == os.getpid():
        os.killpg(0, signal.SIGKILL)
    os._exit(1)


def main():
    job = json.loads(sys.stdin.readline())
    # Watch a private copy of the pipe and give child processes an empty input.
    # On Windows, ffmpeg can hang if it inherits a pipe another thread is reading.
    pipe = os.fdopen(os.dup(0), "rb", buffering=0)
    empty = os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, 0)
    os.close(empty)
    threading.Thread(target=_watch_parent, args=(pipe,), daemon=True).start()
    sys.stdout = sys.stderr  # keep stray prints away from the event stream
    try:
        if job.get("action") == "probe":
            probe(job)
        else:
            path = run_download(job)
            emit("done", path=path, size=Path(path).stat().st_size)
        code = 0
    except Exception as e:  # report every failure to the manager
        emit("error", message=friendly_error(e))
        code = 1
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
