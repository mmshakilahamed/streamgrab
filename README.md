<div align="center">

<img src="docs/images/banner.svg" alt="StreamGrab: a download manager for online video and audio" width="100%">

<br>

![Version](https://img.shields.io/badge/version-1.1.1-1f6feb?style=for-the-badge)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Platforms](https://img.shields.io/badge/Windows%20%7C%20macOS%20%7C%20Linux-6d3fd1?style=for-the-badge)
<br>
![Firefox](https://img.shields.io/badge/Firefox-128%2B-FF7139?style=for-the-badge&logo=firefoxbrowser&logoColor=white)
![Chromium](https://img.shields.io/badge/Chrome%20%7C%20Edge%20%7C%20Brave-4285F4?style=for-the-badge&logo=googlechrome&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-2ea44f?style=for-the-badge)

**A desktop download manager and browser extension for saving online video and audio.**

[✨ Features](#-features) • [🚀 Quick start](#-quick-start) • [🎬 How to use](#-how-to-use) • [🛠️ Troubleshooting](#️-troubleshooting) • [🔒 Privacy](#-privacy-and-security)

</div>

---

## 📖 About

**StreamGrab** pairs a browser extension with a download manager that runs on your own computer.
Play a video, click **⬇ Download this video**, choose a quality, and follow its progress on a
simple dashboard.

<div align="center">
<img src="docs/images/video-button.png" alt="The Download this video button on a playing video, with quality choices" width="85%">
</div>

## ✨ Features

| | Feature | What you get |
|:-:|---|---|
| 🎯 | **Video detection** | Finds HLS and DASH streams and direct video or audio files |
| 🖱️ | **On-video button** | A download button appears on videos as they play |
| 📺 | **Quality choice** | Pick from the available resolutions |
| 🎵 | **Audio only** | Save the sound as MP3 |
| ⚡ | **Multiple connections** | Downloads in parallel where the server supports it |
| ⏯️ | **Pause and resume** | Pause, resume and retry downloads |
| 📋 | **Queue** | Run several downloads at once |
| 🧲 | **Right-click menu** | Send a link or video straight to the app |
| 🌐 | **Paste a link** | Use the dashboard from any browser |
| 📥 | **Normal downloads (new)** | Asks whether StreamGrab should take over files your browser starts downloading, showing the name and size |
| 🔑 | **Site login (optional)** | Download videos from sites you are signed in to |

<div align="center">
<img src="docs/images/dashboard.png" alt="The StreamGrab dashboard showing sample downloads" width="85%">
<br>
<sub>Dashboard shown with sample data</sub>
</div>

## 🧩 How it works

```mermaid
flowchart LR
    A["🎬 Video playing<br>in your browser"] --> B["🧩 Extension<br>detects the stream"]
    B --> C["🖥️ StreamGrab app<br>on your computer"]
    C --> D["⚙️ yt-dlp + FFmpeg<br>download and merge"]
    D --> E["📁 Your<br>Downloads folder"]

    style A fill:#0b1e4b,stroke:#4c8dff,color:#fff
    style B fill:#6d3fd1,stroke:#b79cff,color:#fff
    style C fill:#1f6feb,stroke:#9cc2ff,color:#fff
    style D fill:#0f766e,stroke:#5eead4,color:#fff
    style E fill:#b45309,stroke:#fcd34d,color:#fff
```

## 🚀 Quick start

### 1️⃣ Install Python

Get **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/).

> [!IMPORTANT]
> On Windows, tick **Add python.exe to PATH** during installation.

### 2️⃣ Start the app

Download this repository (**Code → Download ZIP**, then extract it) or clone it. Keep the folder
in a permanent place.

| System | How to start |
|---|---|
| 🪟 **Windows** | Double-click `start-windows.bat` |
| 🍎 **macOS** | Run `python3 run.py` in Terminal, from this folder |
| 🐧 **Linux** | Run `sh start-linux.sh` |

The first start downloads yt-dlp, FFmpeg and a JavaScript runtime, so it takes a few minutes.
The dashboard then opens at <http://127.0.0.1:9614/>. Keep the terminal window open.

### 3️⃣ Add the browser extension

<details open>
<summary><b>🔵 Chrome, Edge, Brave and other Chromium browsers</b></summary>

1. Open `chrome://extensions` (or `edge://extensions`, `brave://extensions`).
2. Turn on **Developer mode**.
3. Click **Load unpacked**.
4. Choose the `extension-chromium` folder.

</details>

<details>
<summary><b>🦊 Firefox 128 or newer: temporary install</b></summary>

1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on…**
3. Choose `extension-firefox/manifest.json`.

Firefox removes temporary add-ons when it closes.

</details>

<details>
<summary><b>🦊 Firefox: permanent install</b></summary>

Firefox requires the extension to be signed by Mozilla.

1. In `extension/build.py`, change the add-on `id` to a unique one of your own.
2. Run `python extension/build.py`.
3. Zip the **contents** of `extension-firefox`.
4. Submit the ZIP at the [Add-on Developer Hub](https://addons.mozilla.org/developers/) and
   choose **On your own** for private distribution.
5. Download the signed `.xpi` file.
6. In `about:addons`, click the gear icon, then **Install Add-on From File…**

</details>

### 4️⃣ Connect them

With the app running, open or reload <http://127.0.0.1:9614/>. When you see
**✓ Extension connected**, reload your video tabs. You're ready! 🎉

## 🎬 How to use

| To do this | Do this |
|---|---|
| Download a playing video | Click **⬇ Download this video**, pick a source, then a quality |
| See everything detected on a page | Click the StreamGrab toolbar icon |
| Download a link | Right-click it and choose **Download with StreamGrab** |
| Download without the extension | Paste the address into the dashboard |
| Change folder or speed settings | Click **Settings** on the dashboard |

> [!TIP]
> On well-known video sites, choose **Video on this page**. Elsewhere, the first stream in the
> list is usually the right one. Adverts can appear in the list too.

> [!NOTE]
> For videos that need a sign-in, tick **Use my site login**. It stays on until you untick it.

Files are saved to `Downloads/StreamGrab` by default.

### 📥 Normal browser downloads

When your browser starts an ordinary file download of **2 MB or more**, StreamGrab holds it for a
moment and asks whether to take it over. The prompt shows the file name and size.

- **Download with StreamGrab:** the browser's own copy is cancelled once the app has started receiving the file.
- **Use the browser**, closing the prompt, or any problem (app not running, one-time links, login errors): the browser carries on with its own download.
- Files under 2 MB, private windows and downloads created by pages in the browser (`blob:` links) are left alone.
- Turn it off any time with **Offer to catch normal file downloads** in the toolbar menu. Video detection keeps working either way.
- The extension now asks for the **downloads** permission.

## ⚠️ Limitations

> [!WARNING]
> - **DRM-protected content is not supported.** This includes most paid streaming services.
>   StreamGrab does not remove copy protection.
> - **Live broadcasts** cannot be downloaded while they are live.
> - **Not every website works.** Sites differ and change often.
> - **Safari and most mobile browsers** have no extension. Paste links into the dashboard instead.
> - It does not take over your browser's ordinary file downloads.

## 🛠️ Troubleshooting

| 😕 Problem | ✅ Try this |
|---|---|
| A site that used to work now fails | Close the app and run `python run.py --update` |
| 401, 403 or "sign in" errors | Tick **Use my site login**, play the video again and re-add it |
| No button on the video | Make sure it is playing, then reload the tab or use the toolbar icon |
| Login download fails after restarting the app | Cookies are not saved: delete the download and add it again |
| "Not connected yet" | Open or reload the dashboard |

## 🔒 Privacy and security

- 🏠 The app listens **only on your own computer**.
- 🚫 StreamGrab has **no accounts, ads or tracking**.
- 🔐 The app requires a private key that ordinary web pages cannot read.
- 🍪 Site cookies go to the app only when **Use my site login** is on. They are not saved in the
  download history.
- 👥 It is designed for a personal computer. Other user accounts on a shared machine could reach it.

## 👩‍💻 For developers

```text
streamgrab/
├── app/streamgrab/       # server, queue, downloader and dashboard (ui/)
├── extension/            # extension source (src/) and build.py
├── extension-chromium/   # ready-to-load Chromium build
├── extension-firefox/    # ready-to-load Firefox build
├── tests/test_app.py     # end-to-end tests with a local media server
├── docs/images/          # README artwork
└── run.py                # setup and launcher
```

```bash
python extension/build.py     # rebuild both extensions
python tests/test_app.py      # needs the app's requirements installed
```

Settings and download history are stored in `~/.streamgrab`.

## 🙏 Built with

[**yt-dlp**](https://github.com/yt-dlp/yt-dlp) • [**FFmpeg**](https://ffmpeg.org/) • [**Python**](https://www.python.org/) • WebExtensions

## 📜 License

Released under the **MIT License**. See the `LICENSE` file.

## ⚖️ Fair use

Download only content you own or have permission to save. Follow copyright law and each
website's terms of use.

<div align="center">

---

⭐ **If StreamGrab is useful to you, consider giving the repository a star!** ⭐

</div>
