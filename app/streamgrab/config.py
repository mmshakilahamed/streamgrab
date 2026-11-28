"""Settings and the pairing token, stored in ~/.streamgrab."""
import json
import os
import secrets
import threading
from pathlib import Path

DEFAULT_PORT = 9614  # the browser extension expects this port

DATA_DIR = Path(os.environ.get("STREAMGRAB_HOME") or Path.home() / ".streamgrab")
CONFIG_FILE = DATA_DIR / "config.json"
STATE_FILE = DATA_DIR / "downloads.json"

DEFAULTS = {
    "download_dir": str(Path.home() / "Downloads" / "StreamGrab"),
    "max_concurrent": 3,
    "connections": 8,
    "prefer_mp4": True,
}

_lock = threading.Lock()


def write_json(path, data):
    """Atomic write, private to the current user."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def read_json(path, fallback):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return fallback


def load():
    with _lock:
        stored = read_json(CONFIG_FILE, {})
        cfg = {**DEFAULTS, **stored}
        if not cfg.get("token"):
            cfg["token"] = secrets.token_urlsafe(32)
        if cfg != stored:
            write_json(CONFIG_FILE, cfg)
        return cfg


def update(changes):
    """Validate and save settings changed from the dashboard."""
    cfg = load()
    if "download_dir" in changes:
        folder = Path(str(changes["download_dir"]).strip()).expanduser()
        if not folder.is_absolute():
            raise ValueError("The download folder must be a full path.")
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ValueError(f"Cannot use that folder: {e}") from e
        cfg["download_dir"] = str(folder)
    for key, low, high in (("max_concurrent", 1, 10), ("connections", 1, 32)):
        if key in changes:
            try:
                cfg[key] = min(high, max(low, int(changes[key])))
            except (TypeError, ValueError) as e:
                raise ValueError(f"{key} must be a number.") from e
    if "prefer_mp4" in changes:
        cfg["prefer_mp4"] = bool(changes["prefer_mp4"])
    with _lock:
        write_json(CONFIG_FILE, cfg)
    return cfg
