"""Builds the loadable extension folders from extension/src.

    python extension/build.py
"""
import json
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGETS = {
    "extension-chromium": {
        "minimum_chrome_version": "110",
        "background": {"service_worker": "background.js"},
    },
    "extension-firefox": {
        "background": {"scripts": ["background.js"]},
        "browser_specific_settings": {"gecko": {
            "id": "streamgrab-713466742489@local",
            "strict_min_version": "128.0",
            "data_collection_permissions": {"required": ["none"]},
        }},
    },
}

for folder, extra in TARGETS.items():
    out = HERE.parent / folder
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(HERE / "src", out)
    manifest = json.loads((HERE / "manifest.base.json").read_text())
    manifest.update(extra)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print("built", out)
