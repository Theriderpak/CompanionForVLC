# SPDX-License-Identifier: GPL-3.0-or-later
"""
Companion for VLC - small helper features for VLC media player (Windows).
VLC itself is never modified.

Feature: seek bar preview - a YouTube-style thumbnail when you hover VLC's seek bar.

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed WITHOUT ANY WARRANTY. See the LICENSE file.

The seek bar preview works like this:
  * finds which file VLC is playing (window title, VLC's command line and
    VLC's recent-files list),
  * reads its length with ffprobe,
  * builds thumbnails for the whole video in one quick pass (cached on disk),
  * shows a click-through preview above the cursor when you hover the seek bar,
    and swaps in the exact frame once the pointer rests.

Run the program again while it is running to open its small control window
(calibrate, start with Windows, quit).
"""
import ctypes
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from ctypes import wintypes
from io import BytesIO

if sys.platform != "win32":
    sys.exit("Companion for VLC only runs on Windows.")

FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.environ.get("APPDATA", APP_DIR), "CompanionForVLC")
os.makedirs(DATA_DIR, exist_ok=True)
CFG_PATH = os.path.join(DATA_DIR, "config.json")
PID_PATH = os.path.join(DATA_DIR, "app.pid")
LOG_PATH = os.path.join(DATA_DIR, "log.txt")

# Windowed apps have no console: send output to a log file.
if sys.stdout is None or sys.stderr is None:
    try:
        _log = open(LOG_PATH, "w", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or _log
        sys.stderr = sys.stderr or _log
    except OSError:
        pass

# Make coordinates physical pixels (must happen before Tk is created).
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import tkinter as tk
from tkinter import messagebox

try:
    from PIL import Image, ImageTk
except ImportError:
    _r = tk.Tk()
    _r.withdraw()
    messagebox.showerror("Companion for VLC", "Pillow is missing.\nRun: python -m pip install pillow")
    sys.exit(1)

APP_NAME = "Companion for VLC"
SUPPORT_URL = "https://theriderpak.gumroad.com/l/companion-for-vlc"  # opened only when clicked
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "CompanionForVLC"

DEFAULT_CFG = {
    "ffmpeg": "ffmpeg",       # optional: full path to a different ffmpeg.exe
    "thumb_width": 240,
    "thumb_count": 600,       # thumbnails per video (longer videos = coarser steps)
    "accurate_seek": False,   # True = always exact frames (slower while moving)
    "show_time": False,       # our own time label (VLC already shows the time)
    "profiles": {},           # seek bar positions saved by Calibrate
    "features": {             # switch features on/off (control window)
        "seek_preview": True,
    },
}

# Guess for VLC 3's normal window; Calibrate replaces it with real values.
DEFAULT_PROFILE = {"left": 56, "right": 56, "y": 52, "tol": 9}

BASE_TITLE = "VLC media player"
SUFFIX = " - " + BASE_TITLE
NO_WINDOW = 0x08000000
LOW_PRIORITY = 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
CACHE = os.path.join(tempfile.gettempdir(), "CompanionForVLC")

# ---------------------------------------------------------------- win32 ----
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE

_vlc_cache = {}


def is_vlc(hwnd):
    """True if the window belongs to vlc.exe."""
    if hwnd in _vlc_cache:
        return _vlc_cache[hwnd]
    if len(_vlc_cache) > 300:
        _vlc_cache.clear()
    ok = False
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    hp = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if hp:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(n)):
            ok = os.path.basename(buf.value).lower() == "vlc.exe"
        kernel32.CloseHandle(hp)
    _vlc_cache[hwnd] = ok
    return ok


def class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def cursor_pos():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt


def client_geometry(hwnd):
    """(screen_x, screen_y, width, height) of the window's client area."""
    cr = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(cr))
    org = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(org))
    return org.x, org.y, cr.right, cr.bottom


def root_window_at(pt):
    h = user32.WindowFromPoint(pt)
    if not h:
        return None
    top = user32.GetAncestor(h, 2)  # GA_ROOT
    return top if top and is_vlc(top) else None


def vlc_titles():
    """Titles of visible VLC main windows ('xyz - VLC media player')."""
    out = []

    def cb(h, _):
        if user32.IsWindowVisible(h):
            t = window_title(h)
            if (t == BASE_TITLE or t.endswith(SUFFIX)) and is_vlc(h):
                out.append(t)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def single_instance():
    """Returns (mutex handle, True if another copy is already running)."""
    h = kernel32.CreateMutexW(None, False, "Local\\CompanionForVLCMutex")
    return h, ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


# ---------------------------------------------------------------- config ----
def load_cfg():
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    if os.path.isfile(CFG_PATH):
        try:
            with open(CFG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception as e:
            print("Could not read config, using defaults:", e)
    return cfg


def save_cfg(cfg):
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def fmt_time(t):
    t = max(0, int(t))
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def find_tool(exe, hint=None):
    """Bundled copy first, then an explicit path, PATH, and winget's folder."""
    for d in (os.path.join(APP_DIR, "ffmpeg"), APP_DIR,
              os.path.join(os.path.dirname(APP_DIR), "vendor")):
        p = os.path.join(d, exe + ".exe")
        if os.path.isfile(p):
            return p
    if hint and hint.lower() not in ("ffmpeg", "ffmpeg.exe") and os.path.isfile(hint):
        return hint
    w = shutil.which(exe)
    if w:
        return w
    la = os.environ.get("LOCALAPPDATA", "")
    for pat in (
        os.path.join(la, "Microsoft", "WinGet", "Links", exe + ".exe"),
        os.path.join(la, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "*", "bin", exe + ".exe"),
    ):
        m = sorted(glob.glob(pat))
        if m:
            return m[-1]
    return None


# ------------------------------------------------------------- autostart ----
def autostart_command():
    if FROZEN:
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(pyw):
        pyw = sys.executable
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def autostart_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(on):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE)
                except OSError:
                    pass
    except OSError as e:
        print("autostart error:", e)


def set_icon(win):
    """Use the app logo for a window (bundled next to the program)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(APP_DIR)
    for p in (os.path.join(base, "assets", "icon.ico"),
              os.path.join(APP_DIR, "assets", "icon.ico")):
        if os.path.isfile(p):
            try:
                win.iconbitmap(p)
            except Exception:
                pass
            return


# ----------------------------------------------------- calibration dialog ----
class CalibrateDialog:
    """Teach the app where VLC's seek bar is: hover each end, press F8 / F9."""

    def __init__(self, parent, cfg):
        self.cfg = cfg
        self.state = "left"
        self.a = None
        self.was = False
        self.note = ""
        w = self.win = tk.Toplevel(parent)
        set_icon(w)
        w.title("Calibrate seek bar")
        w.attributes("-topmost", True)
        w.resizable(False, False)
        tk.Label(w, text="Play any video in VLC, then:", font=("Segoe UI", 10, "bold"),
                 anchor="w").pack(fill="x", padx=18, pady=(16, 4))
        self.step = tk.Label(w, font=("Segoe UI", 11), justify="left", wraplength=380,
                             anchor="w")
        self.step.pack(fill="x", padx=18, pady=4)
        self.status = tk.Label(w, fg="#1a7f37", justify="left", wraplength=380, anchor="w")
        self.status.pack(fill="x", padx=18)
        tk.Label(w, fg="#666666", justify="left", wraplength=380, anchor="w",
                 text="Point at the very ends of the thin seek line (not the knob or the "
                      "time text). Repeat later in fullscreen if you use it.").pack(
            fill="x", padx=18, pady=(8, 4))
        tk.Button(w, text="Done", width=12, command=w.destroy).pack(pady=(6, 16))
        self.refresh()
        self.poll()

    def refresh(self):
        if self.state == "left":
            self.step.configure(text="1.  Hover the LEFT end of the seek bar and press  F8")
        else:
            self.step.configure(text="2.  Hover the RIGHT end of the seek bar and press  F9")
        self.status.configure(text=self.note)

    def poll(self):
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        vk = 0x77 if self.state == "left" else 0x78
        pressed = bool(user32.GetAsyncKeyState(vk) & 0x8000)
        if pressed and not self.was:
            self.capture()
        self.was = pressed
        self.win.after(30, self.poll)

    def capture(self):
        pt = cursor_pos()
        top = root_window_at(pt)
        if top is None:
            self.note = "That point is not over a VLC window. Try again."
        elif self.state == "left":
            self.a = (pt.x, pt.y, top)
            self.state = "right"
            self.note = ""
        else:
            ax, ay, atop = self.a
            if atop != top:
                self.note = "Both points must be in the same VLC window. Start again."
                self.state = "left"
            else:
                x1, x2 = sorted((ax, pt.x))
                ox, oy, cw, ch = client_geometry(top)
                self.cfg["profiles"][class_name(top)] = {
                    "left": x1 - ox,
                    "right": (ox + cw) - x2,
                    "y": (oy + ch) - (ay + pt.y) // 2,
                    "tol": 9,
                }
                save_cfg(self.cfg)
                self.note = ("Saved. It works right away. Repeat in fullscreen "
                             "if you use it, or press Done.")
                self.state = "left"
        self.refresh()


# --------------------------------------------------------- control window ----
def read_pid():
    try:
        with open(PID_PATH, "r") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def control_window(cfg):
    """Shown when the program is started while it is already running."""
    root = tk.Tk()
    root.title(APP_NAME)
    root.resizable(False, False)
    set_icon(root)
    tk.Label(root, justify="left", font=("Segoe UI", 10),
             text="Companion for VLC is running in the background.").pack(
        padx=24, pady=(20, 8), anchor="w")

    tk.Label(root, text="Features", font=("Segoe UI", 9, "bold"), fg="#555555").pack(
        padx=24, anchor="w")
    preview_var = tk.BooleanVar(value=cfg["features"].get("seek_preview", True))

    def toggle_preview():
        cfg["features"]["seek_preview"] = preview_var.get()
        save_cfg(cfg)

    tk.Checkbutton(root, text="Seek bar preview (thumbnail when hovering VLC's seek bar)",
                   variable=preview_var, command=toggle_preview).pack(padx=20, anchor="w")

    time_var = tk.BooleanVar(value=cfg.get("show_time", False))

    def toggle_time():
        cfg["show_time"] = time_var.get()
        save_cfg(cfg)

    tk.Checkbutton(root, text="Show the time in the preview (handy when calibrating)",
                   variable=time_var, command=toggle_time).pack(padx=20, anchor="w")
    tk.Button(root, text="Calibrate seek bar...", width=30,
              command=lambda: CalibrateDialog(root, cfg)).pack(pady=(8, 3))
    tk.Button(root, text="Support the developer", width=30,
              command=lambda: webbrowser.open(SUPPORT_URL)).pack(pady=3)

    var = tk.BooleanVar(value=autostart_enabled())
    tk.Checkbutton(root, text="Start with Windows", variable=var,
                   command=lambda: set_autostart(var.get())).pack(pady=8)

    def quit_app():
        pid = read_pid()
        if pid and pid != os.getpid():
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], creationflags=NO_WINDOW)
        messagebox.showinfo(APP_NAME, "Companion for VLC has been stopped.\n"
                                      "Start it again from the Start menu.", parent=root)
        root.destroy()

    tk.Button(root, text="Quit Companion for VLC", width=30, command=quit_app).pack(pady=3)
    tk.Button(root, text="Close this window", width=30, command=root.destroy).pack(pady=(3, 20))
    root.mainloop()


def first_run_prompt(root, cfg):
    if messagebox.askyesno(
            APP_NAME,
            "Companion for VLC is now running in the background.\n\n"
            "One quick step: show it where VLC's seek bar is.\n"
            "Do that now?", parent=root):
        CalibrateDialog(root, cfg)


# ------------------------------------------------- finding the playing file -
def uri_to_path(uri):
    u = urllib.parse.urlparse(uri)
    if u.scheme != "file":
        return None
    p = urllib.request.url2pathname(u.path)
    if u.netloc:
        p = "\\\\" + u.netloc + p
    return p


def recent_paths():
    """VLC's 'recent media' list, newest first."""
    ini = os.path.join(os.environ.get("APPDATA", ""), "vlc", "vlc-qt-interface.ini")
    try:
        with open(ini, "r", encoding="utf-8", errors="ignore") as f:
            txt = f.read()
    except OSError:
        return []
    m = re.search(r"\[RecentsMRL\](.*?)(?:\r?\n\[|\Z)", txt, re.S)
    block = m.group(1) if m else ""
    out = []
    for uri in re.findall(r"file:///[^\s,\"]+", block):
        p = uri_to_path(uri)
        if p:
            out.append(p)
    return out


def cmdline_paths():
    """Files named on any running vlc.exe command line."""
    text = None
    try:  # wmic is much faster than PowerShell, but missing on newer Windows
        r = subprocess.run(["wmic", "process", "where", "name='vlc.exe'",
                            "get", "commandline", "/format:list"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=NO_WINDOW)
        if r.returncode == 0:
            text = r.stdout
    except Exception:
        pass
    if text is None:
        ps = ("Get-CimInstance Win32_Process -Filter \"name='vlc.exe'\" | "
              "ForEach-Object { $_.CommandLine }")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=15,
                               creationflags=NO_WINDOW)
            text = r.stdout
        except Exception:
            return []
    out = []
    for line in text.splitlines():
        if line.startswith("CommandLine="):
            line = line[len("CommandLine="):]
        for q, b in re.findall(r'"([^"]*)"|(\S+)', line):
            tok = q or b
            if tok.lower().startswith("file:///"):
                tok = uri_to_path(tok) or tok
            if tok.lower().endswith("vlc.exe"):
                continue
            if os.path.isfile(tok):
                out.append(tok)
    return out


def match_title(name, cands):
    n = name.lower()
    for p in cands:
        b = os.path.basename(p).lower()
        if b == n or os.path.splitext(b)[0] == n:
            return p
    return None


# ------------------------------------------------------------------ overlay -
class Overlay:
    def __init__(self, root, thumb_w, show_time=False):
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.97)
        self.win.configure(bg="#111111")
        self.img_lbl = tk.Label(self.win, bg="#000000", bd=0)
        self.img_lbl.pack(padx=2, pady=2)
        self.txt = tk.Label(self.win, fg="white", bg="#111111",
                            font=("Segoe UI", 10, "bold"))
        self.placeholder = ImageTk.PhotoImage(
            Image.new("RGB", (thumb_w, thumb_w * 9 // 16), "#000000"))
        self.visible = False
        self._last = None
        self._ref = None
        self.show_time = None
        self.set_show_time(show_time)  # VLC already shows the time, so off by default
        self.win.update_idletasks()
        try:  # click-through + never takes focus
            hwnd = user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            ex = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x08000000 | 0x80)
        except Exception:
            pass

    def set_show_time(self, on):
        on = bool(on)
        if on == self.show_time:
            return
        self.show_time = on
        if on:
            self.txt.pack(pady=(0, 3))
        else:
            self.txt.pack_forget()
        self._last = None

    def show(self, photo, text, cx, bar_y, min_x, max_x):
        photo = photo or self.placeholder
        text = text if self.show_time else ""
        key = (id(photo), text)
        if key != self._last:
            self.img_lbl.configure(image=photo)
            self._ref = photo
            self.txt.configure(text=text)
            self.win.update_idletasks()
            self._last = key
        w = self.win.winfo_reqwidth()
        h = self.win.winfo_reqheight()
        x = int(min(max(cx - w // 2, min_x), max(min_x, max_x - w)))
        y = int(bar_y - h - 42)
        self.win.geometry(f"+{x}+{y}")
        if not self.visible:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.visible = True

    def hide(self):
        if self.visible:
            self.win.withdraw()
            self.visible = False
            self._last = None


# ------------------------------------------------------------------ app -----
class App:
    def __init__(self, root, cfg, ffmpeg, ffprobe):
        self.cfg = cfg
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.root = root
        self.overlay = Overlay(self.root, cfg["thumb_width"], cfg.get("show_time", False))

        self.path = None
        self.length = 0.0
        self.gen = 0
        self.imgs = {}      # (gen, idx) -> PIL image (quick thumbnails)
        self.photos = {}    # (gen, idx) -> PhotoImage
        self.want = None
        self.sprites = None       # (gen, folder) holding the pre-made thumbnails
        self.sprite_proc = None
        self.exact = {}           # (gen, second) -> exact frame (PIL)
        self.exact_photos = {}    # (gen, second) -> PhotoImage
        self._rest_x = None
        self._rest_since = 0.0
        self.ev = threading.Event()
        self._cfg_check = 0
        try:
            self._cfg_mtime = os.path.getmtime(CFG_PATH)
        except OSError:
            self._cfg_mtime = 0

        threading.Thread(target=self.resolve_loop, daemon=True).start()
        threading.Thread(target=self.worker, daemon=True).start()
        self.tick()

    # ---- which file is VLC playing?
    def resolve_loop(self):
        last = object()
        while True:
            try:
                titles = vlc_titles()
                title = titles[0] if titles else None
                if title != last:
                    last = title
                    self.set_path(None, 0)  # hide the old video's preview at once
                    self.apply_title(title)
            except Exception as e:
                print("resolver error:", e)
            time.sleep(0.25)

    def apply_title(self, title):
        if not title or title == BASE_TITLE:
            return self.set_path(None, 0)
        name = title[: -len(SUFFIX)]

        cands = [p for p in recent_paths() if os.path.isfile(p)]
        path = match_title(name, cands)
        if not path:  # slower lookup, only when the quick one misses
            more = [p for p in cmdline_paths() if os.path.isfile(p)]
            path = match_title(name, more)
            cands = more + cands
        if not path:  # VLC may be showing the file's embedded title instead
            n = name.strip().lower()
            for p in cands[:8]:
                if n and n in self.tag_titles(p):
                    path = p
                    break
        if not path:
            # Live stream, network URL or anything we cannot match to a local
            # file: show no preview rather than risk another video's frames.
            print(f"No local file matches '{name}' (stream or unsupported); preview off.")
            return self.set_path(None, 0)

        self.set_path(path, self.probe_duration(path))

    def tag_titles(self, path):
        """Lower-cased title strings VLC could show for this file."""
        if not self.ffprobe:
            return set()
        try:
            r = subprocess.run(
                [self.ffprobe, "-v", "error", "-show_entries", "format_tags=title,artist",
                 "-of", "json", path],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10, creationflags=NO_WINDOW)
            tags = (json.loads(r.stdout).get("format", {}).get("tags") or {})
        except Exception:
            return set()
        tags = {k.lower(): str(v).strip().lower() for k, v in tags.items()}
        t, a = tags.get("title", ""), tags.get("artist", "")
        out = set()
        if t:
            out.add(t)
            if a:
                out.add(f"{a} - {t}")
        return out

    def probe_duration(self, path):
        if not self.ffprobe:
            return 0.0
        try:
            r = subprocess.run(
                [self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", path],
                capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
            return float(r.stdout.strip())
        except Exception:
            return 0.0

    def set_path(self, path, length):
        if path == self.path:
            return
        self.length = float(length or 0)
        self.path = path
        self.gen += 1
        self.imgs = {}
        self.photos = {}
        self.exact = {}
        self.exact_photos = {}
        self.sprites = None
        if self.sprite_proc:
            try:
                self.sprite_proc.terminate()
            except Exception:
                pass
        if path and self.length > 0:
            print("Now playing:", path, f"({fmt_time(self.length)})")
            threading.Thread(target=self.sprite_job,
                             args=(self.gen, path, self.length), daemon=True).start()
        else:
            print("No previewable file.", path or "")

    # ---- thumbnails
    def step(self, length):
        return max(1.0, length / self.cfg["thumb_count"])

    def grab(self, path, t, accurate=False):
        cmd = [self.ffmpeg, "-v", "error", "-ss", f"{t:.3f}"]
        if not (accurate or self.cfg["accurate_seek"]):
            cmd.append("-noaccurate_seek")
        cmd += ["-i", path, "-frames:v", "1", "-an", "-sn",
                "-vf", f"scale={self.cfg['thumb_width']}:-2",
                "-pix_fmt", "yuvj420p", "-f", "image2pipe",
                "-vcodec", "mjpeg", "-q:v", "5", "-"]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=20,
                               creationflags=NO_WINDOW)
            if p.returncode != 0 or not p.stdout:
                return None
            return Image.open(BytesIO(p.stdout)).convert("RGB")
        except Exception:
            return None

    def worker(self):
        while True:
            self.ev.wait()
            self.ev.clear()
            req = self.want
            if not req:
                continue
            gen, path, kind, k, t = req
            store = self.exact if kind == "e" else self.imgs
            if gen != self.gen or (gen, k) in store:
                continue
            im = self.grab(path, t, accurate=(kind == "e"))
            if im and gen == self.gen:
                if len(store) > 400:
                    store.clear()
                store[(gen, k)] = im

    def sprite_job(self, gen, path, length):
        """Make every thumbnail in ONE fast pass (keyframes only) and cache it
        on disk, so hovering is instant and re-opening the same video is too."""
        step = self.step(length)
        try:
            st = os.stat(path)
        except OSError:
            return
        sig = f"{path}|{st.st_size}|{st.st_mtime}|{self.cfg['thumb_width']}|{step:.3f}"
        d = os.path.join(CACHE, hashlib.md5(sig.encode("utf-8", "ignore")).hexdigest()[:16])
        os.makedirs(d, exist_ok=True)
        if gen != self.gen:
            return
        self.sprites = (gen, d)
        done = os.path.join(d, "done")
        if os.path.isfile(done):
            return
        cmd = [self.ffmpeg, "-v", "error", "-y", "-skip_frame", "nokey", "-i", path,
               "-an", "-sn",
               "-vf", f"fps=1/{step:.3f},scale={self.cfg['thumb_width']}:-2",
               "-pix_fmt", "yuvj420p", "-q:v", "5", os.path.join(d, "%05d.jpg")]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                    creationflags=NO_WINDOW | LOW_PRIORITY)
        except Exception as e:
            print("thumbnail job failed:", e)
            return
        self.sprite_proc = proc
        rc = proc.wait()
        if rc == 0 and gen == self.gen:
            open(done, "w").close()

    def load_sprite(self, idx):
        sp = self.sprites
        if not sp or sp[0] != self.gen:
            return None
        f = os.path.join(sp[1], f"{idx + 1:05d}.jpg")
        try:
            if not os.path.isfile(f):
                return None
            im = Image.open(f)
            im.load()
            return im.convert("RGB")
        except Exception:
            return None

    # ---- UI thread
    def maybe_reload(self):
        now = time.time()
        if now - self._cfg_check < 2:
            return
        self._cfg_check = now
        try:
            m = os.path.getmtime(CFG_PATH)
            if m != self._cfg_mtime:
                self._cfg_mtime = m
                fresh = load_cfg()
                self.cfg["profiles"] = fresh["profiles"]
                self.cfg["features"] = fresh["features"]
                self.cfg["show_time"] = fresh.get("show_time", False)
                self.overlay.set_show_time(self.cfg["show_time"])
        except OSError:
            pass

    def tick(self):
        try:
            self.maybe_reload()
            self.update()
        except Exception as e:
            print("tick error:", e)
            self.overlay.hide()
        self.root.after(35, self.tick)

    def update(self):
        if not self.cfg["features"].get("seek_preview", True):
            return self.overlay.hide()
        pt = cursor_pos()
        top = root_window_at(pt)
        if top is None:
            return self.overlay.hide()

        cls = class_name(top)
        prof = self.cfg["profiles"].get(cls)
        t_ = window_title(top)
        if prof is None and (t_ == BASE_TITLE or t_.endswith(SUFFIX)):
            prof = DEFAULT_PROFILE
        if prof is None:
            return self.overlay.hide()

        ox, oy, cw, ch = client_geometry(top)
        left = ox + prof["left"]
        right = ox + cw - prof["right"]
        ycen = oy + ch - prof["y"]
        if right <= left or abs(pt.y - ycen) > prof["tol"] or not (left <= pt.x <= right):
            return self.overlay.hide()
        if not self.path or self.length <= 0:
            return self.overlay.hide()

        frac = (pt.x - left) / (right - left)
        t = frac * self.length
        step = self.step(self.length)
        n = int(self.length / step) + 1
        idx = min(int(round(t / step)), n - 1)
        key = (self.gen, idx)

        photo = self.photos.get(key)
        if photo is None:
            im = self.imgs.get(key) or self.load_sprite(idx)
            if im is not None:
                photo = self.photos[key] = ImageTk.PhotoImage(im)
            else:  # not ready yet: fetch this moment quickly, blank meanwhile
                self.want = (self.gen, self.path, "i", idx, idx * step)
                self.ev.set()

        # Quick thumbnails are keyframe-based and can be a few seconds off.
        # Once the pointer rests, fetch the exact frame and swap it in.
        now = time.time()
        if pt.x != self._rest_x:
            self._rest_x = pt.x
            self._rest_since = now
        sec = int(round(t))
        ekey = (self.gen, sec)
        eph = self.exact_photos.get(ekey)
        if eph is None and ekey in self.exact:
            if len(self.exact_photos) > 400:
                self.exact_photos.clear()
            eph = self.exact_photos[ekey] = ImageTk.PhotoImage(self.exact[ekey])
        if eph is None and now - self._rest_since > 0.12:
            self.want = (self.gen, self.path, "e", sec, float(sec))
            self.ev.set()
        shown = eph if eph is not None else photo
        self.overlay.show(shown, fmt_time(t), pt.x, ycen, ox, ox + cw)


def clean_cache():
    """Drop cached thumbnails older than a week."""
    try:
        now = time.time()
        for name in os.listdir(CACHE):
            p = os.path.join(CACHE, name)
            if now - os.path.getmtime(p) > 7 * 86400:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def main():
    cfg = load_cfg()

    if "--calibrate" in sys.argv:  # developer shortcut
        root = tk.Tk()
        root.withdraw()
        dlg = CalibrateDialog(root, cfg)
        dlg.win.protocol("WM_DELETE_WINDOW", root.destroy)
        root.mainloop()
        return

    _mutex, already = single_instance()
    if already:
        control_window(cfg)
        return

    ffmpeg = find_tool("ffmpeg", cfg.get("ffmpeg"))
    if not ffmpeg:
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror(APP_NAME, "ffmpeg was not found.\nPlease reinstall Companion for VLC.")
        return
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        sib = os.path.join(os.path.dirname(ffmpeg), "ffprobe.exe")
        ffprobe = sib if os.path.isfile(sib) else None

    try:
        with open(PID_PATH, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    clean_cache()

    first_run = not os.path.isfile(CFG_PATH)
    if first_run:
        save_cfg(cfg)

    root = tk.Tk()
    root.withdraw()
    App(root, cfg, ffmpeg, ffprobe)
    if first_run:
        root.after(800, lambda: first_run_prompt(root, cfg))
    print("Running.")
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
