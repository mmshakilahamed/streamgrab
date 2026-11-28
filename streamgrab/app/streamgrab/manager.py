"""The download queue: starts workers, tracks progress, pause/resume/cancel."""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import config
from .util import clean_headers, is_web_url, safe_name, write_cookie_file
from .worker import PREFIX

APP_ROOT = Path(__file__).resolve().parent.parent
RUNNING = ("downloading", "processing")
PRIVATE = ("headers", "cookies", "dest_dir", "temp_dir")


def spawn_worker(job):
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP
                                   | subprocess.CREATE_NO_WINDOW)
    else:
        kwargs["start_new_session"] = True
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "streamgrab.worker"], cwd=APP_ROOT, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", **kwargs)
    proc.stdin.write(json.dumps(job) + "\n")
    proc.stdin.flush()  # stays open: closing it tells the worker to quit
    return proc


def kill_tree(proc):
    """Stop a worker together with any ffmpeg process it started."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        pass


def probe(url, headers, cookies, kind, timeout=90):
    cookiefile = write_cookie_file(cookies)
    proc = None
    try:
        proc = spawn_worker({"action": "probe", "url": url, "kind": kind,
                             "headers": clean_headers(headers), "cookiefile": cookiefile})
        timer = threading.Timer(timeout, kill_tree, [proc])
        timer.start()
        # Drain stderr so a chatty extractor cannot block the pipe.
        threading.Thread(target=proc.stderr.read, daemon=True).start()
        result, error = None, "Timed out while looking up this video."
        for line in proc.stdout:
            if line.startswith(PREFIX):
                msg = json.loads(line[len(PREFIX):])
                if msg["event"] == "probed":
                    result = msg["result"]
                elif msg["event"] == "error":
                    error = msg["message"]
        proc.wait()
        timer.cancel()
        if result is None:
            raise ValueError(error)
        return result
    finally:
        if proc:
            kill_tree(proc)
        if cookiefile:
            Path(cookiefile).unlink(missing_ok=True)


class Manager:
    def __init__(self):
        self.lock = threading.RLock()
        self.jobs = {}
        self.procs = {}
        self.closing = False
        self.dirty = False
        for job in config.read_json(config.STATE_FILE, []):
            if job.get("status") in RUNNING:
                job["status"] = "paused"
            job.update(speed=None, eta=None, cookies=None)
            self.jobs[job["id"]] = job
        threading.Thread(target=self._saver, daemon=True).start()
        self._schedule()

    # ---- public operations -------------------------------------------------
    def add(self, request):
        url = str(request.get("url") or "").strip()
        if not is_web_url(url):
            raise ValueError("Enter a full http:// or https:// address.")
        kind = request.get("kind") if request.get("kind") in ("page", "file", "stream") else "auto"
        quality = str(request.get("quality") or "best")
        if quality not in ("best", "audio") and not (quality.isdigit() and len(quality) < 5):
            raise ValueError("Unknown quality.")
        cfg = config.load()
        job_id = uuid.uuid4().hex[:12]
        dest = Path(cfg["download_dir"])
        title = str(request.get("title") or "").strip()
        filename = None
        # Stream and file links usually have meaningless names ("master", "video"),
        # so prefer the page title the extension sends along.
        if title and kind in ("file", "stream"):
            filename = self._free_name(dest, safe_name(title, 110))
        job = {
            "id": job_id, "url": url, "kind": kind, "quality": quality,
            "title": title or unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or url,
            "filename": filename, "headers": clean_headers(request.get("headers")),
            "cookies": request.get("cookies") or None,
            "dest_dir": str(dest), "temp_dir": str(dest / ".streamgrab-temp" / job_id),
            "status": "queued", "added": time.time(), "percent": None, "downloaded": 0,
            "total": None, "speed": None, "eta": None, "note": "", "error": None,
            "path": None,
        }
        with self.lock:
            self.jobs[job_id] = job
            self.dirty = True
        self._schedule()
        return self._public(job)

    def _free_name(self, folder, name):
        taken = {j["filename"] for j in self.jobs.values()
                 if j["filename"] and j["status"] != "canceled"}
        if folder.is_dir():
            taken |= {p.stem for p in folder.iterdir() if p.is_file()}
        candidate, n = name, 1
        while candidate in taken:
            candidate = f"{name} ({n})"
            n += 1
        return candidate

    def list(self):
        with self.lock:
            return [self._public(j) for j in
                    sorted(self.jobs.values(), key=lambda j: -j["added"])]

    def action(self, job_id, action):
        with self.lock:
            job = self.jobs.get(job_id)
            if not job:
                raise KeyError(job_id)
            status = job["status"]
            proc = None
            if action == "pause" and status in (*RUNNING, "queued"):
                job.update(status="paused", speed=None, eta=None)
                proc = self.procs.get(job_id)
            elif action == "resume" and status in ("paused", "error"):
                job.update(status="queued", error=None)
            elif action in ("cancel", "remove"):
                job.update(status="canceled", speed=None, eta=None)
                proc = self.procs.get(job_id)
            elif action not in ("pause", "resume"):
                raise ValueError("Unknown action.")
            self.dirty = True
        if proc:
            kill_tree(proc)
        if action in ("cancel", "remove"):
            if status != "completed":
                self._clean_temp(job)
            if action == "remove":
                with self.lock:
                    self.jobs.pop(job_id, None)
        self._schedule()

    def shutdown(self):
        with self.lock:
            self.closing = True
            procs = list(self.procs.values())
            for job in self.jobs.values():
                if job["status"] in (*RUNNING, "queued"):
                    job["status"] = "paused"
        for proc in procs:
            kill_tree(proc)
        self._save()

    # ---- internals ---------------------------------------------------------
    def _public(self, job):
        return {k: v for k, v in job.items() if k not in PRIVATE}

    def _clean_temp(self, job):
        temp = Path(job["temp_dir"])
        for _ in range(5):  # Windows may hold files briefly after a kill
            shutil.rmtree(temp, ignore_errors=True)
            if not temp.exists():
                break
            time.sleep(0.3)
        try:
            temp.parent.rmdir()
        except OSError:
            pass

    def _schedule(self):
        cfg = config.load()
        with self.lock:
            if self.closing:
                return
            # A job that was just paused stays in self.procs until its process has exited.
            free = cfg["max_concurrent"] - len(self.procs)
            queued = sorted((j for j in self.jobs.values()
                             if j["status"] == "queued" and j["id"] not in self.procs),
                            key=lambda j: j["added"])
            for job in queued[:max(0, free)]:
                self._start(job, cfg)

    def _start(self, job, cfg):
        cookiefile = None
        try:
            cookiefile = write_cookie_file(job.get("cookies"))
            Path(job["dest_dir"]).mkdir(parents=True, exist_ok=True)
            proc = spawn_worker({
                "action": "download", "url": job["url"], "kind": job["kind"],
                "quality": job["quality"], "filename": job["filename"],
                "headers": job["headers"], "cookiefile": cookiefile,
                "dest_dir": job["dest_dir"], "temp_dir": job["temp_dir"],
                "connections": cfg["connections"], "prefer_mp4": cfg["prefer_mp4"]})
        except OSError as e:
            job.update(status="error", error=f"Could not start: {e}")
            if cookiefile:
                Path(cookiefile).unlink(missing_ok=True)
            return
        job.update(status="downloading", error=None, note="Looking up video…")
        self.procs[job["id"]] = proc
        threading.Thread(target=self._follow, args=(job, proc, cookiefile), daemon=True).start()

    def _follow(self, job, proc, cookiefile):
        log = deque(maxlen=20)
        drain = threading.Thread(target=lambda: log.extend(proc.stderr), daemon=True)
        drain.start()
        for line in proc.stdout:
            if not line.startswith(PREFIX):
                continue
            try:
                msg = json.loads(line[len(PREFIX):])
            except ValueError:
                continue  # cut off by a pause
            event = msg.pop("event")
            with self.lock:
                if job["status"] not in RUNNING:
                    if event != "done":
                        continue
                if event == "progress":
                    job.update(status="downloading", **msg)
                elif event == "processing":
                    job.update(status="processing", speed=None, eta=None, note=msg["note"])
                elif event == "meta" and msg.get("title"):
                    if not job["filename"] or job["kind"] == "auto":
                        job["title"] = msg["title"]
                elif event == "done" and job["status"] != "canceled":
                    job.update(status="completed", path=msg["path"], total=msg["size"],
                               downloaded=msg["size"], percent=100, speed=None, eta=None,
                               note="", title=Path(msg["path"]).name)
                elif event == "error":
                    job.update(status="error", error=msg["message"], speed=None, eta=None)
                self.dirty = True
        proc.wait()
        drain.join(2)
        if cookiefile:
            Path(cookiefile).unlink(missing_ok=True)
        with self.lock:
            if job["status"] in RUNNING:
                detail = (log[-1].strip() if log else f"exit code {proc.returncode}")
                job.update(status="error", error=f"The download stopped: {detail[:300]}",
                           speed=None, eta=None)
            self.procs.pop(job["id"], None)
            self.dirty = True
            finished = job["status"] == "completed"
        if finished:
            self._clean_temp(job)
        self._schedule()

    def _save(self):
        with self.lock:
            # Cookies are deliberately never written to the history file.
            data = [{k: v for k, v in j.items() if k != "cookies"}
                    for j in self.jobs.values() if j["status"] != "canceled"]
            self.dirty = False
            config.write_json(config.STATE_FILE, data)

    def _saver(self):
        while not self.closing:
            time.sleep(1)
            if self.dirty:
                try:
                    self._save()
                except OSError as e:
                    print("Could not save the download list:", e, file=sys.stderr)
