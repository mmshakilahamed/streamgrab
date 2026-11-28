# StreamGrab

A local download manager for video and audio streams, plus a browser extension that puts a
**Download this video** button on videos as they play.

## 1. Start the app

You need **Python 3.10 or newer** (https://www.python.org/downloads/). On Windows, tick
"Add python.exe to PATH" while installing.

| System  | Start it with |
|---------|---------------|
| Windows | double-click `start-windows.bat` |
| macOS   | right-click `start-mac.command`, choose Open |
| Linux   | `./start-linux.sh` |

The first start downloads the components it needs (yt-dlp, ffmpeg, a JavaScript runtime),
so give it a few minutes. A dashboard then opens at http://127.0.0.1:9614/.
Keep the terminal window open while you use the app.

If macOS says the file cannot be run, open Terminal in this folder and type `python3 run.py`.
Recent macOS versions may also need you to allow it under System Settings > Privacy & Security.

## 2. Add the browser extension

Keep this folder in a permanent place; the browser loads the extension from it.

**Chrome, Edge, Brave, Opera, Vivaldi**
1. Open `chrome://extensions` (Edge: `edge://extensions`).
2. Turn on **Developer mode**.
3. Click **Load unpacked** and choose the `extension-chromium` folder.

**Firefox (128 or newer)**
1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on** and choose `extension-firefox/manifest.json`.

Firefox removes temporary add-ons when it closes. To install it permanently, zip the
*contents* of `extension-firefox` and have Mozilla sign it for self-distribution
("unlisted") at https://addons.mozilla.org/developers/, which needs a free account.

## 3. Connect them (once)

With the app running, open or reload http://127.0.0.1:9614/. The page shows
**Extension connected**. Then reload any video tabs that were already open.

## Using it

* **On a video:** press play, click **Download this video**, pick a source, then a quality.
* **Toolbar icon:** lists everything detected in the current tab.
* **Right-click** a link or video: **Download with StreamGrab**.
* **Any browser, no extension:** paste the address into the dashboard.
* **Which source to pick:** on well-known sites choose *Video on this page*. Elsewhere the
  first stream in the list is usually right. Adverts can appear in the list too.
* **Login-only videos:** tick **Use my site login**. This passes that site's cookies to the
  app on your computer. It stays on until you untick it.
* Pause, resume and retry from the dashboard. Settings there control the folder, the number
  of simultaneous downloads and connections per download. Files go to
  `Downloads/StreamGrab` by default.

## What it cannot do

* **DRM-protected video** (Netflix, Prime Video, Disney+, Hotstar, most paid or rented
  content). StreamGrab does not remove copy protection.
* **Live broadcasts** while they are live.
* **Every website.** Some use methods that neither detection nor yt-dlp can handle, and
  sites change often.
* Browsers without extension support here (Safari, most mobile browsers). Paste links instead.
* It does not take over your browser's ordinary file downloads.

## Troubleshooting

| Problem | Try |
|---------|-----|
| A site that used to work now fails | Close the app, run `python run.py --update` |
| 401 / 403 / "sign in" errors | Tick **Use my site login**, play the video again, re-add it |
| No button on the video | Reload the tab; check the toolbar icon; make sure the video is playing |
| Failed after restarting the app | Login cookies are not saved to disk; remove it and add it again |
| "Not connected yet" | Open or reload the dashboard |

## Safety and fair use

The app listens only on your own computer and requires a private key that web pages cannot
read. It is meant for a personal computer: other user accounts on a shared machine could
reach it. Download only what you have the right to save. Many sites' terms restrict
downloading.

## For developers

    app/streamgrab/       server.py, manager.py, worker.py, segmented.py, ui/
    extension/src/        extension source
    extension/build.py    rebuilds extension-chromium/ and extension-firefox/
    tests/test_app.py     end-to-end tests against a local media server (needs yt-dlp)

Settings and history are kept in `~/.streamgrab`. Downloading is powered by
[yt-dlp](https://github.com/yt-dlp/yt-dlp) and [FFmpeg](https://ffmpeg.org/).
