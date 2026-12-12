<p align="center"><img src="assets/icon.png" alt="Companion for VLC logo" width="128"></p>

# Companion for VLC

Small helper features for VLC media player on Windows (VLC 3.x). **VLC is not
modified**, and nothing is sent over the network. Not affiliated with or endorsed
by VideoLAN.

## Features

* **Seek bar preview:** a YouTube-style thumbnail when you hover VLC's seek bar
  (VLC's own tooltip already shows the time). VLC has no such feature and can't be extended to draw one, so Companion
  for VLC watches the mouse and shows a preview frame above the cursor.

More features can be added to the same app. Each one has an on/off switch in the
control window.

## Install

1. Download **`CompanionForVLC-Setup.exe`** from the [latest release](../../releases/latest).
2. Run it and click through. It is a per-user install (no admin rights) and works
   offline: Python and FFmpeg are bundled.
3. When it starts, follow the one-time calibration prompt (hover the left end of
   VLC's seek bar, press **F8**, hover the right end, press **F9**).

That's it. Open a video in VLC and hover the seek bar.

Run **Companion for VLC** from the Start menu again at any time to open its control
window: switch features on or off, calibrate again (for example for fullscreen),
start with Windows, or quit.

> **Windows SmartScreen / antivirus:** the installer is not code-signed, so Windows
> may show "Windows protected your PC" (More info, then Run anyway). Programs built
> with PyInstaller are also occasionally flagged by antivirus heuristics. Each
> release includes `SHA256SUMS.txt`, and you can build it yourself (see below).

## How it works

* Finds the file VLC is playing from its window title, command line and recent-files list.
* Builds thumbnails for the whole video in one quick background pass (keyframes
  only) and caches them in `%TEMP%\CompanionForVLC`, so hovering is instant.
* Quick thumbnails can be a few seconds off, so when the pointer rests for a
  moment it fetches the exact frame for that second and swaps it in.

## Limitations

* Local files only (not network streams).
* Live streams, network URLs and anything that can't be matched to a local file get
  no preview (it never shows frames from a different video). If VLC shows a title
  that is neither the file name nor the file's embedded title, there is no preview.
* The seek bar position comes from calibration. To check it, open the control window,
  tick **Show the time in the preview**, and compare it with VLC's own hover time.
  If they differ, calibrate again, pointing at the very ends of the line.

## Support

Companion for VLC is free and always will be. If it's useful to you and you'd like to
say thanks, you can [support the developer here](https://theriderpak.gumroad.com/l/companion-for-vlc)
(pay what you like). It helps with bug fixes and new features. The same link is behind
the **Support the developer** button in the app's control window; the app itself never
connects to the internet, and that button only opens the page in your browser when you
click it. Starring the repo on GitHub helps too.

## Uninstall

Settings, Apps, **Companion for VLC**, Uninstall.

## Build it yourself

Releases are built by GitHub Actions (`.github/workflows/release.yml`): push a tag
like `v1.0.0` and the installer appears under Releases.

To build locally you need Python 3.10+, [Inno Setup 6](https://jrsoftware.org/isdl.php)
and `ffmpeg.exe` + `ffprobe.exe` (plus DLLs if it's a "shared" build) in a `vendor` folder:

```powershell
.\build.ps1 -Version 1.0.0
# -> dist\installer\CompanionForVLC-Setup.exe
```

To run from source: `python -m pip install pillow` then `python src\companion_for_vlc.py`
(it finds ffmpeg in `vendor\`, next to the script, or on PATH).

## License

GNU General Public License v3.0 or later (see `LICENSE`). If you share a modified
version, you must also share its source under the same license. The installer
bundles FFmpeg (LGPL); see `THIRD_PARTY_NOTICES.md`.
