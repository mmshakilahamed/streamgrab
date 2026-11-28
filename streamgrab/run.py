"""Starts StreamGrab. The first run installs what it needs into ./.venv.

    python run.py              start the app
    python run.py --update     update the download engine first
"""
import os
import subprocess
import sys
import time
import urllib.request
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STAMP = VENV / "streamgrab-installed"
UPDATE_EVERY = 3 * 24 * 3600  # sites change often, so keep yt-dlp fresh


def pip(*args):
    return subprocess.call([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                            "--upgrade", *args]) == 0


def running():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://127.0.0.1:9614/api/ping", timeout=2) as r:
            return b"StreamGrab" in r.read()
    except OSError:
        return False


def install(update):
    if not PYTHON.exists():
        print("First run: setting up (this needs internet and takes a few minutes)…")
        try:
            venv.create(VENV, with_pip=True, clear=True)
        except (OSError, subprocess.CalledProcessError) as e:
            sys.exit(f"Could not create the environment: {e}\n"
                     "On Debian/Ubuntu run: sudo apt install python3-venv")
    first = not STAMP.exists()
    if not (first or update or time.time() - STAMP.stat().st_mtime > UPDATE_EVERY):
        return
    ok = pip("-r", str(ROOT / "app" / "requirements.txt"))
    if not ok and first:
        # Optional extras are not available on every system; try the essentials.
        print("Retrying without optional components…")
        ok = pip("yt-dlp[default]", "requests", "imageio-ffmpeg")
    if ok:
        STAMP.touch()
    elif first:
        sys.exit("Installation failed. Check your internet connection and try again.")
    else:
        print("Could not check for updates; starting with the installed version.")


def main():
    if sys.version_info < (3, 10):
        sys.exit("StreamGrab needs Python 3.10 or newer: https://www.python.org/downloads/")
    args = [a for a in sys.argv[1:] if a != "--update"]
    if not running():  # never replace files under a running copy
        install("--update" in sys.argv)
    elif "--update" in sys.argv:
        sys.exit("Close StreamGrab first, then update.")
    command = [str(PYTHON if PYTHON.exists() else sys.executable), "-m", "streamgrab", *args]
    child = subprocess.Popen(command, cwd=ROOT / "app")
    while True:
        try:
            sys.exit(child.wait())
        except KeyboardInterrupt:
            pass  # the app received it too and is shutting down


if __name__ == "__main__":
    main()
