# Third-party notices

Companion for VLC is not affiliated with or endorsed by VideoLAN. "VLC" is a
trademark of VideoLAN.

Companion for VLC itself is licensed under the GNU GPL v3.0 or later (see `LICENSE`).
It runs FFmpeg as a separate program and does not link against it.

The installer bundles the following software.

## FFmpeg (ffmpeg.exe, ffprobe.exe and their DLLs)

* Licensed under the **GNU LGPL, version 2.1 or later**. The full license text is
  installed next to the binaries (`ffmpeg\FFMPEG-LICENSE.txt`).
* The binaries are unmodified LGPL "shared" builds from
  https://github.com/BtbN/FFmpeg-Builds (build scripts and exact build
  configuration are published there).
* FFmpeg source code: https://ffmpeg.org/download.html
  (the corresponding source for each build is available from the BtbN project).
* The DLLs are shipped as separate files, so you can replace them with another
  compatible FFmpeg build by overwriting the files in the `ffmpeg` folder.
* FFmpeg is a trademark of Fabrice Bellard.

## Python and Pillow

* Python (PSF License) - https://www.python.org/
* Pillow (MIT-CMU / HPND license) - https://python-pillow.org/
* PyInstaller (GPL v2 with a special exception that allows bundling it into
  programs under any license) - https://pyinstaller.org/
