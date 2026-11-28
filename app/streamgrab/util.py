"""Small helpers: file names, external tools, cookies."""
import importlib
import os
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def safe_name(name, max_bytes=180):
    """Turn any string into a file name that is valid on Windows, macOS and Linux."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', " ", str(name or ""))
    name = re.sub(r"\s+", " ", name).strip(" .")
    stem, ext = os.path.splitext(name)
    if len(ext) > 12:
        stem, ext = name, ""
    while len((stem + ext).encode("utf-8")) > max_bytes and stem:
        stem = stem[:-1]
    stem = stem.rstrip(" .") or "download"
    if stem.split(".")[0].upper() in _RESERVED:
        stem = "_" + stem
    return stem + ext


def unique_path(path):
    path = Path(path)
    candidate, n = path, 1
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


def is_web_url(url):
    try:
        parts = urlsplit(url)
    except (ValueError, TypeError):
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        return importlib.import_module("imageio_ffmpeg").get_ffmpeg_exe()
    except Exception:
        return None


def find_deno():
    """yt-dlp needs a JavaScript runtime for some sites, YouTube in particular."""
    try:
        return importlib.import_module("deno").find_deno_bin()
    except Exception:
        return shutil.which("deno")


def clean_headers(headers):
    """Only forward the few headers that video servers commonly check."""
    allowed = {"referer": "Referer", "origin": "Origin", "user-agent": "User-Agent"}
    out = {}
    for key, value in (headers or {}).items():
        name = allowed.get(str(key).lower())
        if name and isinstance(value, str) and value and "\r" not in value and "\n" not in value:
            out[name] = value[:4000]
    return out


def write_cookie_file(cookies):
    """Write browser cookies to a private temporary Netscape cookie file."""
    lines = ["# Netscape HTTP Cookie File"]
    for c in (cookies or [])[:1000]:
        try:
            domain, name, value = c["domain"], c["name"], c["value"]
            path = c.get("path") or "/"
            expires = int(c.get("expirationDate") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        fields = [domain, "TRUE" if domain.startswith(".") else "FALSE", path,
                  "TRUE" if c.get("secure") else "FALSE", str(expires), name, value]
        if any(not isinstance(f, str) or re.search(r"[\t\r\n]", f) for f in fields):
            continue
        lines.append("\t".join(fields))
    if len(lines) == 1:
        return None
    fd, path = tempfile.mkstemp(prefix="streamgrab-", suffix=".cookies")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path
