#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
creality - drive a Creality K-series printer (K2, K2 Plus, K2 Pro, K1 ...) from the terminal.

How it talks to the printer (all on your LAN, nothing goes through the cloud):
  * Moonraker HTTP API, port 7125 ...... status, files, upload, start/pause/resume/cancel, G-code
  * Creality websocket, port 9999 ...... time left, light, fans, model code (what Creality Print uses)
How it slices:
  * the engine inside Creality Print (CrealityPrint.exe --cli) with its stock printer profiles

Made for people and for AI agents alike: every command takes --json, exit codes are stable,
and anything that makes the printer move or heat asks first unless --yes is given.

Exit codes: 0 ok, 1 error, 2 usage, 3 Creality Print missing, 4 printer offline,
            5 refused (busy, or needs --yes), 6 print ended cancelled/failed (watch).
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import datetime as dt
import glob
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERSION = "1.0.0"
DOWNLOAD_URL = "https://www.creality.com/pages/download-software"
MOONRAKER_PORT = int(os.environ.get("CREALITY_MOONRAKER_PORT") or 7125)
WS_PORT = int(os.environ.get("CREALITY_WS_PORT") or 9999)
WEB_PORT = int(os.environ.get("CREALITY_WEB_PORT") or 4408)

EXIT_OK, EXIT_ERR, EXIT_USAGE, EXIT_NO_APP, EXIT_OFFLINE, EXIT_REFUSED, EXIT_JOB_FAILED = 0, 1, 2, 3, 4, 5, 6
EXIT_STILL_RUNNING = 7  # watch --until-done --timeout: gave up waiting, the print is still going

HOME = os.path.expanduser("~")
CONFIG_DIR = os.environ.get("CREALITY_HOME") or os.path.join(HOME, ".creality")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

# Creality's internal model codes (the "model" field the printer reports), from Creality Print's machineList.json.
MODEL_CODES = {
    "F001": "Ender-3 V3", "F002": "Ender-3 V3 Plus", "F003": "CR-10 SE", "F004": "Ender-5 Max",
    "F005": "Ender-3 V3 KE", "F006": "CR-M4 SE", "F008": "K2 Plus", "F009": "Ender-3 V4",
    "F012": "K2 Pro", "F016": "K2 SE", "F018": "Creality Hi", "F021": "K2", "F022": "SPARKX i7",
    "F025": "Sermoon M300", "F027": "Ender-3 V3 Mega", "F029": "GS-03", "F030": "SPARKX i8",
    "F033": "Ender-3 V3 Neo", "F038": "mBox", "F039": "K3",
}
BED_SIZES = {  # x, y, z in mm
    "K2": (260, 260, 260), "K2 Plus": (350, 350, 350), "K2 Pro": (300, 300, 300), "K2 SE": (220, 215, 245),
    "K1": (220, 220, 250), "K1C": (220, 220, 250), "K1 Max": (300, 300, 300), "Creality Hi": (260, 260, 300),
    "K3": (260, 260, 260),
}
ACTIVE_STATES = ("printing", "paused", "pausing", "stopping", "resuming")
# Creality websocket "state": the K2 runs its pre-print phase (self-check, z-align, homing, levelling, heating)
# while Klipper still says "standby", so this is the only reliable "a job is running" signal.
WS_STATES = {0: "standby", 1: "printing", 2: "complete", 3: "error", 4: "cancelled", 5: "paused",
             6: "pausing", 7: "stopping", 8: "resuming"}


# --------------------------------------------------------------------------------------------
# Console: colours (colorama when present), unicode, the logo
# --------------------------------------------------------------------------------------------

def _enable_windows_vt() -> None:
    if os.name != "nt":
        return
    try:
        import colorama  # type: ignore
        if hasattr(colorama, "just_fix_windows_console"):
            colorama.just_fix_windows_console()
        else:
            colorama.init()
        return
    except ImportError:
        pass
    try:  # no colorama: switch on VT processing ourselves
        import ctypes
        k = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)
    except Exception:
        pass


try:
    from colorama import Fore as _F, Style as _S  # type: ignore
    CODES = {
        "red": _F.LIGHTRED_EX, "green": _F.LIGHTGREEN_EX, "yellow": _F.LIGHTYELLOW_EX, "blue": _F.LIGHTBLUE_EX,
        "magenta": _F.LIGHTMAGENTA_EX, "cyan": _F.LIGHTCYAN_EX, "white": _F.LIGHTWHITE_EX, "grey": _F.LIGHTBLACK_EX,
        "dcyan": _F.CYAN, "dgreen": _F.GREEN, "orange": _F.YELLOW, "bold": _S.BRIGHT, "dim": _S.DIM,
        "reset": _S.RESET_ALL,
    }
except ImportError:
    CODES = {
        "red": "\x1b[91m", "green": "\x1b[92m", "yellow": "\x1b[93m", "blue": "\x1b[94m", "magenta": "\x1b[95m",
        "cyan": "\x1b[96m", "white": "\x1b[97m", "grey": "\x1b[90m", "dcyan": "\x1b[36m", "dgreen": "\x1b[32m",
        "orange": "\x1b[33m", "bold": "\x1b[1m", "dim": "\x1b[2m", "reset": "\x1b[0m",
    }

ASCII_MAP = str.maketrans({
    "█": "#", "▀": '"', "▄": "_", "━": "=", "┳": "T", "▼": "V", "╭": "+", "╮": "+", "╰": "+", "╯": "+",
    "─": "-", "│": "|", "·": "-", "░": "-", "▕": "[", "▏": "]", "✓": "+", "✗": "x", "°": "", "…": "...",
    "→": "->", "•": "*", "⏸": "||", "■": "#", "▶": ">",
})


class Style:
    def __init__(self, color: bool, uni: bool, depth: int = 4):
        self.color, self.uni, self.depth = color, uni, depth  # depth: 24 truecolor, 8 = 256 colours, 4 = 16

    @property
    def truecolor(self) -> bool:
        return self.depth >= 24

    def __call__(self, text: str, *names: str) -> str:
        text = self.t(text)
        if not self.color or not names:
            return text
        return "".join(CODES[n] for n in names) + text + CODES["reset"]

    def t(self, text: str) -> str:
        return text if self.uni else text.translate(ASCII_MAP)

    def rgb(self, text: str, rgb: tuple, fallback="cyan") -> str:
        text = self.t(text)
        if not self.color:
            return text
        if self.depth >= 24:
            return "\x1b[38;2;%d;%d;%dm%s\x1b[0m" % (rgb[0], rgb[1], rgb[2], text)
        if self.depth >= 8:
            r, g, b = (int(round(c / 255 * 5)) for c in rgb)
            return "\x1b[38;5;%dm%s\x1b[0m" % (16 + 36 * r + 6 * g + b, text)
        names = (fallback,) if isinstance(fallback, str) else fallback
        return "".join(CODES[n] for n in names) + text + CODES["reset"]


def color_depth() -> int:
    forced = os.environ.get("CREALITY_COLORS", "")
    if forced.isdigit():
        return {16: 4, 256: 8}.get(int(forced), 24 if int(forced) >= 24 else 4)
    if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return 24
    if os.environ.get("WT_SESSION") or os.environ.get("TERM_PROGRAM") in ("vscode", "iTerm.app", "WezTerm", "Hyper", "mintty"):
        return 24
    if os.name == "nt":  # Windows 10+ console host and Windows Terminal both render 24-bit colour
        return 24
    if os.environ.get("TERM_PROGRAM") == "Apple_Terminal" or "256" in os.environ.get("TERM", ""):
        return 8
    return 4


def make_style(args) -> Style:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    uni = "utf" in (sys.stdout.encoding or "").lower() and not os.environ.get("CREALITY_ASCII") and not getattr(args, "ascii", False)
    want_color = (sys.stdout.isatty() or os.environ.get("FORCE_COLOR")) and not os.environ.get("NO_COLOR") \
        and not getattr(args, "json", False) and not getattr(args, "no_color", False)
    if want_color:
        _enable_windows_vt()
    return Style(bool(want_color), uni, color_depth())


# The Creality mark and wordmark as ASCII art (drawn by the user, ascii-art.txt), coloured in logo().
_LOGO_ART = r"""
                                        ..::...
                                       .*####*:.
                                     ..*##**##*.
                                    .:**********:.
                                    .+**********+:.
                                  ..+************+..
                                 ..++++***::***++++:.
                                 .=++++#*. ..*#*++++.
                               ..=++++#*:.   :*#+++++...
                              ..=++++*#-.     :#*+++++..
                              .=+++++#-       .:#+++++=..
                            ..=+++++#=.        .-#+++++=.
                           ..======*+.         ..=*======..
                           .======++.            .+*======..
                         ..=======+.   ...:::..   .=+======..
                         .-======+:..:-==+**+==-:...+=======..
                        .-=======+:++==*######*+==+:=========..
                      ..============+************++===========.
                     ..-=========++++++++++++++++++++==========.
                     .-========+++++++=-::..::-=+++++++=========..
                    .==============:...         ..:==============.
                  ..-=========-:..                ....:-=========-.
                  .:======:.....                       ....:======:
                   .:-:..                                    ..:-:.


  ..-+++++++.-++++++++-.   .:=++++++=.    .-.     .++.      :++:+++++++++++=..    :++:
 .#@@%%%%%%%:+@@%%%%%%@@..-@@@%%%%%%#.    -@@..   .@%.      :@%-%%%%@@@%%%@@%:. .*@%.
:@@=.        +@=......#@--@@:........   .=@@@#:   .@%.      :@%:   .#@:   .=@@=-%@+.
=@#.         +@=-@@@@@@+ +@@@@@@@@@@#. .=@%:=@%.  .@%.      :@%:   .#@:     .#@@%.
:@@=         +@=..+@@=.. -@@:........  =@@:  =@%:..@%.      :@%:   .#@:      .%%-.
 .%@@@@@@@@%:+@=   .#@%-  -@@@@@@@@@#.=@%.-%@@@@%:.@@@@@@@@#-@%:   .#@:      .%%-
   .-=======.:=:     :==:. .:=======-:==..=======-.-=======-.==.   .-=.      .==.
""".strip("\n").split("\n")
_MARK_ROWS = next(i for i, ln in enumerate(_LOGO_ART) if not ln.strip())  # mark above the blank line, wordmark below
_LOGO_WIDTH = max(len(ln) for ln in _LOGO_ART)

# Colours sampled from the real logo: forest green at the tip, olive-lime body, a brighter inner stroke.
_BODY_STOPS = [(0.0, (38, 122, 62)), (0.22, (72, 148, 60)), (0.45, (122, 174, 58)), (1.0, (148, 190, 62))]


def _grad_stops(stops, t: float) -> tuple:
    t = max(0.0, min(1.0, t))
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        if t <= p1:
            f = 0 if p1 == p0 else (t - p0) / (p1 - p0)
            return tuple(int(c0[k] + (c1[k] - c0[k]) * f) for k in range(3))
    return stops[-1][1]


def _mark_colour(ch: str, row: int) -> tuple:
    """(rgb, 16-colour fallback) for one character of the mark."""
    if ch in "#*":
        if row <= 5:                       # the tip
            rgb = _grad_stops([(0, (34, 128, 64)), (1, (52, 150, 70))], row / 5)
        elif row <= 13:                    # inner triangle stroke: bright at the top, deep green at the bottom
            rgb = _grad_stops([(0, (72, 200, 96)), (1, (28, 138, 70))], (row - 6) / 7)
        else:                              # the inner chevron
            rgb = (36, 132, 64) if ch == "#" else (92, 160, 62)
        return rgb, ("dgreen",)
    base = _grad_stops(_BODY_STOPS, row / max(1, _MARK_ROWS - 1))
    if ch in ".:":
        return tuple(int(c * 0.7) for c in base), ("dgreen", "dim")
    return base, ("dgreen",) if row < 6 else ("green",)


def logo(st: Style, tagline: bool = True) -> str:
    try:
        cols = shutil.get_terminal_size((100, 30)).columns
    except (OSError, ValueError):
        cols = 100
    if cols < _LOGO_WIDTH + 2:
        return logo_compact(st, tagline)
    out = []
    for r, line in enumerate(_LOGO_ART):
        if r < _MARK_ROWS:
            out.append("".join(ch if ch == " " else st.rgb(ch, *_mark_colour(ch, r)) for ch in line))
        else:  # the wordmark keeps the terminal's own text colour, so it reads on dark and light themes
            out.append("".join(ch if ch == " " else st(ch, "bold") if ch in "@%#" else st(ch, "dim") if ch in ".:"
                               else st(ch) for ch in line))
    if tagline:
        text = f"K2 command line  ·  slice · send · watch · control  ·  v{VERSION}"
        pad = max(0, (_LOGO_WIDTH - len(text)) // 2)
        out += ["", " " * pad + st("K2 command line", "bold") + st(text[len("K2 command line"):], "grey")]
    return "\n".join(out)


# Compact fallback for narrow terminals: hand-drawn block font, 5 rows high.
_FONT = {
    "C": [" █████", "██    ", "██    ", "██    ", " █████"],
    "R": ["█████ ", "██  ██", "█████ ", "██ ██ ", "██  ██"],
    "E": ["██████", "██    ", "█████ ", "██    ", "██████"],
    "A": [" ████ ", "██  ██", "██████", "██  ██", "██  ██"],
    "L": ["██    ", "██    ", "██    ", "██    ", "██████"],
    "I": ["██", "██", "██", "██", "██"],
    "T": ["██████", "  ██  ", "  ██  ", "  ██  ", "  ██  "],
    "Y": ["██  ██", "██  ██", " ████ ", "  ██  ", "  ██  "],
}
# A little enclosed printer: frame, gantry, hot nozzle, a part growing layer by layer, bed.
_ICON = [
    "╭─────────────╮",
    "│ ━━━━━┳━━━━━ │",
    "│      ▼      │",
    "│    ▄███▄    │",
    "│   ███████   │",
    "│ ▀▀▀▀▀▀▀▀▀▀▀ │",
    "╰─────────────╯",
]
_GRAD = [(22, 92, 46), (52, 140, 60), (112, 168, 56), (150, 188, 62)]


def _lerp_grad(x: float) -> tuple:
    x = max(0.0, min(1.0, x)) * (len(_GRAD) - 1)
    i = min(int(x), len(_GRAD) - 2)
    f = x - i
    a, b = _GRAD[i], _GRAD[i + 1]
    return tuple(int(a[k] + (b[k] - a[k]) * f) for k in range(3))


def logo_compact(st: Style, tagline: bool = True) -> str:
    word = "CREALITY"
    rows = [" ".join(_FONT[ch][r] for ch in word) for r in range(5)]
    width = len(rows[0])
    # 16-colour fallback: letter by letter from cyan to green
    letter_cols, col = [], 0
    for i, ch in enumerate(word):
        w = len(_FONT[ch][0])
        letter_cols.append((col, col + w, ["dgreen", "dgreen", "dgreen", "green", "green", "green", "green", "green"][i]))
        col += w + 1

    def fallback_for(x):
        for a, b, c in letter_cols:
            if a <= x < b + 1:
                return c
        return "green"

    out = []
    for r, icon_line in enumerate(_ICON):
        line = ""
        for x, ch in enumerate(icon_line):
            if ch in "╭─╮│╰╯":
                line += st.rgb(ch, (120, 130, 145), "grey")
            elif ch in "━┳":
                line += st.rgb(ch, (160, 166, 172), "grey")
            elif ch == "▼":
                line += st.rgb(ch, (255, 120, 20), "orange")
            elif ch in "█▄":
                line += st.rgb(ch, _lerp_grad((x - 3) / 9), "cyan")
            elif ch == "▀":
                line += st.rgb(ch, (95, 100, 110), "grey")
            else:
                line += ch
        line += "   "
        if 1 <= r <= 5:
            text = rows[r - 1]
            for x, ch in enumerate(text):
                line += st.rgb(ch, _lerp_grad(x / max(1, width - 1)), fallback_for(x)) if ch != " " else " "
        elif r == 6:
            line += st("K2 command line", "bold") + st("  ·  slice · send · watch · control  ·  v" + VERSION, "grey")
        out.append(line)
    return "\n".join(out)


# --------------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------------

class CrealityError(Exception):
    def __init__(self, msg: str, code: int = EXIT_ERR, hint: str = ""):
        super().__init__(msg)
        self.code, self.hint = code, hint


def fmt_dur(sec) -> str:
    if sec is None:
        return "?"
    sec = int(max(0, sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s" if m < 10 else f"{m}m"
    return f"{s}s"


def fmt_compact_dur(sec) -> str:
    sec = int(max(0, sec or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return (f"{h}h" if h else "") + (f"{m}m" if m or h else "") + f"{s}s"


def parse_dur(text: str):
    """'1h 2m 3s', '16m 8s', '4h8m32s', '2d 1h' -> seconds."""
    if not text:
        return None
    total, found = 0, False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", text):
        found = True
        total += float(num) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
    return int(total) if found else None


def fmt_size(n) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def bar(st: Style, pct, width: int = 24) -> str:
    pct = max(0.0, min(100.0, float(pct or 0)))
    filled = int(round(width * pct / 100))
    if st.uni:
        return st("▕", "grey") + st("█" * filled, "green") + st("░" * (width - filled), "grey") + st("▏", "grey")
    return "[" + st("#" * filled, "green") + "-" * (width - filled) + "]"


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def fit_width(line: str, width: int) -> str:
    """Cut a coloured line to `width` visible characters (keeps escape codes intact, resets at the end)."""
    if len(_ANSI_RE.sub("", line)) <= width:
        return line
    out, seen, i = [], 0, 0
    while i < len(line) and seen < width - 1:
        m = _ANSI_RE.match(line, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        out.append(line[i])
        seen += 1
        i += 1
    return "".join(out) + "…" + ("\x1b[0m" if "\x1b[" in line else "")


def term_width(default: int = 100) -> int:
    try:
        return shutil.get_terminal_size((default, 24)).columns
    except (OSError, ValueError):
        return default


def load_config() -> dict:
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg = json.load(f)
            return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="config.", suffix=".tmp", dir=CONFIG_DIR)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    for attempt in range(10):  # another creality process may hold the file for a moment (Windows)
        try:
            os.replace(tmp, CONFIG_FILE)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    try:
        os.unlink(tmp)
    except OSError:
        pass


def model_name(code_or_name) -> str:
    if not code_or_name:
        return ""
    return MODEL_CODES.get(str(code_or_name).strip(), str(code_or_name).strip())


# --------------------------------------------------------------------------------------------
# Creality Print (the required desktop app): find it, read its saved printers and profiles
# --------------------------------------------------------------------------------------------

def _version_key(v: str):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4]) or (0,)


def _registry_installs():
    out = []
    if os.name != "nt":
        return out
    try:
        import winreg  # type: ignore
    except ImportError:
        return out
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, path in roots:
        try:
            key = winreg.OpenKey(hive, path)
        except OSError:
            continue
        for i in range(4096):
            try:
                sub = winreg.EnumKey(key, i)
            except OSError:
                break
            try:
                sk = winreg.OpenKey(key, sub)
                name = winreg.QueryValueEx(sk, "DisplayName")[0]
            except OSError:
                continue
            if "creality print" not in str(name).lower():
                continue

            def val(n):
                try:
                    return winreg.QueryValueEx(sk, n)[0]
                except OSError:
                    return ""
            loc = val("InstallLocation") or os.path.dirname(str(val("DisplayIcon")).split(",")[0].strip('"'))
            if loc:
                out.append((os.path.join(loc, "CrealityPrint.exe"), str(val("DisplayVersion"))))
    return out


def find_creality_print() -> dict | None:
    """Locate the newest Creality Print install. Returns {exe, version, root, profiles, data} or None."""
    cands = []
    env = os.environ.get("CREALITY_PRINT_EXE")
    if env:
        cands.append((env, ""))
    if os.name == "nt":
        bases = {os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")}
        if os.environ.get("LOCALAPPDATA"):
            bases.add(os.path.join(os.environ["LOCALAPPDATA"], "Programs"))
        for base in filter(None, bases):
            for pat in (("Creality", "Creality Print*", "CrealityPrint.exe"), ("Creality Print*", "CrealityPrint.exe")):
                cands += [(p, "") for p in glob.glob(os.path.join(base, *pat))]
        cands += _registry_installs()
    elif sys.platform == "darwin":
        for app in glob.glob("/Applications/Creality*Print*.app") + glob.glob(os.path.join(HOME, "Applications", "Creality*Print*.app")):
            cands.append((os.path.join(app, "Contents", "MacOS", "CrealityPrint"), ""))
    else:
        w = shutil.which("CrealityPrint") or shutil.which("crealityprint")
        if w:
            cands.append((w, ""))
        cands += [(p, "") for p in glob.glob(os.path.join(HOME, "Applications", "*Creality*Print*.AppImage"))]
    best = None
    for exe, ver in cands:
        if not exe or not os.path.isfile(exe):
            continue
        root = os.path.dirname(exe)
        if not ver:
            m = re.search(r"(\d+(?:\.\d+)+)", os.path.basename(root))
            ver = m.group(1) if m else ""
        if sys.platform == "darwin":
            res = os.path.join(os.path.dirname(root), "Resources")
        else:
            res = os.path.join(root, "resources")
        info = {"exe": exe, "version": ver, "root": root, "resources": res,
                "profiles": os.path.join(res, "profiles", "Creality")}
        if best is None or _version_key(ver) > _version_key(best["version"]):
            best = info
    if best:
        best["data"] = creality_print_data_dir()
        best["full_version"] = _full_version(best)
    return best


def creality_print_data_dir() -> str | None:
    if os.name == "nt":
        base = os.path.join(os.environ.get("APPDATA", ""), "Creality", "Creality Print")
    elif sys.platform == "darwin":
        base = os.path.join(HOME, "Library", "Application Support", "Creality", "Creality Print")
    else:
        base = os.path.join(HOME, ".config", "Creality", "Creality Print")
    dirs = [d for d in glob.glob(os.path.join(base, "*")) if os.path.isdir(d) and re.match(r"\d", os.path.basename(d))]
    if not dirs:
        return None
    dirs.sort(key=lambda d: (os.path.exists(os.path.join(d, "deviceInfo.json")), _version_key(os.path.basename(d))))
    return dirs[-1]


def creality_print_conf(cp: dict | None) -> dict:
    """Creality Print's settings file (JSON followed by a '# MD5 checksum' line)."""
    data = (cp or {}).get("data") or creality_print_data_dir()
    if not data:
        return {}
    try:
        with open(os.path.join(data, "Creality.conf"), encoding="utf-8", errors="replace") as f:
            text = "\n".join(ln for ln in f.read().splitlines() if not ln.lstrip().startswith("#"))
        conf = json.loads(text)
        return conf if isinstance(conf, dict) else {}
    except (OSError, ValueError):
        return {}


def selected_presets(cp: dict | None) -> dict:
    """The machine / process / filament currently picked in Creality Print's sidebar."""
    pr = creality_print_conf(cp).get("presets") or {}
    fil = pr.get("filaments") or pr.get("filament") or []
    if isinstance(fil, str):
        fil = [fil]
    return {"machine": pr.get("machine") or "", "process": pr.get("process") or "", "filament": (fil or [""])[0]}


def _full_version(cp: dict) -> str:
    """The real running version. The uninstall entry goes stale after in-app updates, Creality.conf does not."""
    conf = creality_print_conf(cp)
    v = (conf.get("app") or {}).get("version") if isinstance(conf.get("app"), dict) else None
    if not v:
        m = re.search(r'"(?:app_)?version"\s*:\s*"(\d+\.\d+\.\d+(?:\.\d+)?)"', json.dumps(conf))
        v = m.group(1) if m else None
    if v:
        return v
    data = cp.get("data")
    if data:
        try:
            with open(os.path.join(data, "ota_result.json"), encoding="utf-8") as f:
                v = str(json.load(f).get("to_version") or "").replace("-release", "")
                if re.match(r"\d+\.\d+", v):
                    return v
        except (OSError, ValueError, AttributeError):
            pass
    return cp.get("version", "")


def creality_print_printers(cp: dict | None) -> list:
    """Printers saved in Creality Print's device list (deviceInfo.json)."""
    data = (cp or {}).get("data") or creality_print_data_dir()
    if not data:
        return []
    try:
        with open(os.path.join(data, "deviceInfo.json"), encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for group in info.get("groups", []):
        for p in group.get("list", []):
            if p.get("address"):
                out.append({"host": p["address"], "mac": p.get("mac", ""), "model_code": p.get("model", ""),
                            "model": model_name(p.get("model")), "name": p.get("name", "").strip(),
                            "source": "Creality Print"})
    return out


def require_creality_print(st: Style, interactive: bool) -> dict:
    cp = find_creality_print()
    if cp:
        return cp
    msg = "Creality Print is not installed (it is needed for slicing and printer profiles)."
    if interactive and sys.stdin.isatty():
        print(st("✗ ", "red") + msg, file=sys.stderr)
        print("  Download it here: " + st(DOWNLOAD_URL, "cyan"), file=sys.stderr)
        try:
            ans = input("  Open the download page now? [y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans in ("y", "yes", "j", "ja"):
            import webbrowser
            webbrowser.open(DOWNLOAD_URL)
    raise CrealityError(msg, EXIT_NO_APP, hint=f"Install Creality Print from {DOWNLOAD_URL}, then run `creality doctor`.")


# --------------------------------------------------------------------------------------------
# Moonraker (HTTP, port 7125)
# --------------------------------------------------------------------------------------------

class Moonraker:
    def __init__(self, host: str, port: int = MOONRAKER_PORT, timeout: float = 8.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.base = f"http://{host}:{port}"

    def request(self, method: str, path: str, params: dict | None = None, body=None, timeout: float | None = None, raw=False):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
        data, headers = None, {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif method == "POST":
            data = b""
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail)["error"]["message"]
            except (ValueError, KeyError, TypeError):
                detail = re.sub(r"<[^>]+>", " ", detail).strip()[:300]
            raise CrealityError(f"printer refused {method} {path}: HTTP {e.code} {detail}")
        except (urllib.error.URLError, socket.timeout, ConnectionError, OSError, http.client.HTTPException) as e:
            reason = getattr(e, "reason", e)
            raise CrealityError(f"cannot reach the printer at {self.host}:{self.port} ({reason})", EXIT_OFFLINE,
                                hint="Is the printer on and on the same network? Try `creality detect --scan`.")
        if raw:
            return payload
        try:
            return json.loads(payload.decode("utf-8")).get("result")
        except (ValueError, AttributeError):
            raise CrealityError(f"unexpected reply from {path}")

    def get(self, path, params=None, **kw):
        return self.request("GET", path, params, **kw)

    def post(self, path, params=None, body=None, **kw):
        return self.request("POST", path, params, body, **kw)

    def query(self, objects) -> dict:
        res = self.post("/printer/objects/query", body={"objects": {o: None for o in objects}})
        return (res or {}).get("status", {})

    def gcode(self, script: str, timeout: float = 120.0):
        return self.post("/printer/gcode/script", body={"script": script}, timeout=timeout)

    def files(self) -> list:
        res = self.get("/server/files/list", {"root": "gcodes"}) or []
        return sorted(res, key=lambda f: f.get("modified", 0), reverse=True)

    def gcode_root(self) -> str:
        try:
            for r in self.get("/server/files/roots") or []:
                if r.get("name") == "gcodes":
                    return r.get("path", "")
        except CrealityError:
            pass
        return "/mnt/UDISK/printer_data/gcodes"

    def upload(self, path: str, remote_name: str, progress=None, timeout: float = 900.0) -> dict:
        boundary = "----creality" + uuid.uuid4().hex
        safe = remote_name.replace('"', "'").replace("\\", "_").replace("/", "_")
        pre = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"root\"\r\n\r\ngcodes\r\n"
               f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{safe}\"\r\n"
               f"Content-Type: application/octet-stream\r\n\r\n").encode("utf-8")
        post = f"\r\n--{boundary}--\r\n".encode("utf-8")
        size = os.path.getsize(path)
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.putrequest("POST", "/server/files/upload")
            conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
            conn.putheader("Content-Length", str(len(pre) + size + len(post)))
            conn.endheaders()
            conn.send(pre)
            sent = 0
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(256 * 1024)
                    if not chunk:
                        break
                    conn.send(chunk)
                    sent += len(chunk)
                    if progress:
                        progress(sent, size)
            conn.send(post)
            resp = conn.getresponse()
            body = resp.read()
        except (OSError, http.client.HTTPException) as e:
            raise CrealityError(f"upload to {self.host} failed: {e}", EXIT_OFFLINE)
        finally:
            conn.close()
        if resp.status >= 300:
            raise CrealityError(f"upload refused: HTTP {resp.status} {body[:200]!r}")
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            return {}

    def download(self, remote: str, dest: str, progress=None) -> int:
        url = f"{self.base}/server/files/gcodes/{urllib.parse.quote(remote)}"
        try:
            with urllib.request.urlopen(url, timeout=60) as r, open(dest + ".part", "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if progress:
                        progress(got, total)
        except (urllib.error.URLError, OSError) as e:
            raise CrealityError(f"download failed: {e}", EXIT_OFFLINE)
        os.replace(dest + ".part", dest)
        return got


# --------------------------------------------------------------------------------------------
# Creality websocket (port 9999) - minimal RFC 6455 client, stdlib only
# --------------------------------------------------------------------------------------------

class CrealityWS:
    def __init__(self, host: str, port: int = WS_PORT, timeout: float = 4.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock: socket.socket | None = None
        self.buf = b""

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc):
        self.close()

    def connect(self):
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as e:
            raise CrealityError(f"cannot open the Creality websocket on {self.host}:{self.port} ({e})", EXIT_OFFLINE)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET / HTTP/1.1\r\nHost: {self.host}:{self.port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        resp = b""
        try:
            while b"\r\n\r\n" not in resp:
                chunk = self.sock.recv(4096)
                if not chunk or len(resp) > 65536:
                    raise CrealityError("websocket handshake failed", EXIT_OFFLINE)
                resp += chunk
        except OSError as e:
            self.sock.close()
            self.sock = None
            raise CrealityError(f"websocket handshake with {self.host} timed out ({e})", EXIT_OFFLINE)
        head, _, rest = resp.partition(b"\r\n\r\n")
        if b" 101" not in head.split(b"\r\n", 1)[0]:
            raise CrealityError("printer refused the websocket upgrade", EXIT_OFFLINE)
        self.buf = rest

    def close(self):
        if self.sock:
            try:
                self._send_frame(0x8, b"")
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def _send_frame(self, opcode: int, payload: bytes):
        n = len(payload)
        head = bytearray([0x80 | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i & 3] for i, b in enumerate(payload)))

    def send_json(self, obj):
        self._send_frame(0x1, json.dumps(obj).encode("utf-8"))

    def _parse_frame(self):
        b = self.buf
        if len(b) < 2:
            return None
        fin, op, masked, n, pos = b[0] & 0x80, b[0] & 0x0F, b[1] & 0x80, b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, pos = struct.unpack(">H", b[2:4])[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, pos = struct.unpack(">Q", b[2:10])[0], 10
        mask = b""
        if masked:
            if len(b) < pos + 4:
                return None
            mask, pos = b[pos:pos + 4], pos + 4
        if len(b) < pos + n:
            return None
        data = b[pos:pos + n]
        if masked:
            data = bytes(x ^ mask[i & 3] for i, x in enumerate(data))
        self.buf = b[pos + n:]
        return fin, op, data

    def recv_text(self, timeout: float) -> str:
        """Next text message. Raises socket.timeout when nothing arrives in time."""
        deadline = time.time() + timeout
        parts = b""
        while True:
            frame = self._parse_frame()
            if frame is None:
                left = deadline - time.time()
                if left <= 0:
                    raise socket.timeout()
                self.sock.settimeout(left)
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise ConnectionError("websocket closed by printer")
                self.buf += chunk
                continue
            fin, op, data = frame
            if op == 0x9:
                self._send_frame(0xA, data)
                continue
            if op == 0xA:
                continue
            if op == 0x8:
                raise ConnectionError("websocket closed by printer")
            parts += data
            if fin:
                return parts.decode("utf-8", "replace")

    def snapshot(self, wait: float = 2.5, quiet: float = 0.45) -> dict:
        """Ask for the full parameter set and merge everything that arrives until the line goes quiet."""
        self.send_json({"method": "get", "params": {"reqPrinterPara": 1}})
        merged, deadline = {}, time.time() + wait
        while time.time() < deadline:
            try:
                msg = self.recv_text(min(quiet if merged else 1.2, max(0.05, deadline - time.time())))
            except socket.timeout:
                if merged:
                    break
                continue
            except (ConnectionError, OSError):
                break
            try:
                d = json.loads(msg)
            except ValueError:
                continue
            if isinstance(d, dict):
                merged.update(d)
        return merged

    def set(self, params: dict, settle: float = 0.6) -> dict:
        self.send_json({"method": "set", "params": params})
        got, deadline = {}, time.time() + settle
        while time.time() < deadline:
            try:
                d = json.loads(self.recv_text(max(0.05, deadline - time.time())))
                if isinstance(d, dict):
                    got.update(d)
            except (socket.timeout, ValueError, ConnectionError, OSError):
                break
        return got


def ws_file_info(host: str, wait: float = 2.5) -> dict:
    """Creality's own per-file data from the printer: {name: {time_s, material, filament_mm, nozzle, bed, ...}}."""
    out = {}
    try:
        with CrealityWS(host, timeout=min(4.0, wait + 1)) as ws:
            ws.send_json({"method": "get", "params": {"reqGcodeFile": 1}})
            deadline = time.time() + wait
            while time.time() < deadline and not out:
                try:
                    d = json.loads(ws.recv_text(max(0.05, deadline - time.time())))
                except (socket.timeout, ValueError):
                    continue
                for f in (d.get("retGcodeFileInfo2") or []) if isinstance(d, dict) else []:
                    if isinstance(f, dict) and f.get("name"):
                        out[f["name"]] = {
                            "time_s": f.get("timeCost"), "material": f.get("material"),
                            "filament_mm": f.get("consumables"), "nozzle_c": (f.get("nozzleTemp") or 0) / 100 or None,
                            "bed_c": (f.get("bedTemp") or 0) / 100 or None,
                            "height_mm": (f.get("modelZ") or 0) / 100 or None, "software": f.get("software"),
                        }
    except (CrealityError, OSError, ConnectionError):
        pass
    return out


def ws_snapshot(host: str, wait: float = 2.5) -> dict:
    try:
        with CrealityWS(host, timeout=min(4.0, wait + 1)) as ws:
            return ws.snapshot(wait=wait)
    except (CrealityError, OSError, ConnectionError):
        return {}


# --------------------------------------------------------------------------------------------
# Printer selection and discovery
# --------------------------------------------------------------------------------------------

def known_printers(cfg: dict, cp: dict | None) -> list:
    seen, out = set(), []
    for p in list((cfg.get("printers") or {}).values()) + creality_print_printers(cp):
        if p.get("host") and p["host"] not in seen:
            seen.add(p["host"])
            out.append(dict(p))
    return out


def port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe(host: str, timeout: float = 2.5, with_ws: bool = True) -> dict:
    info = {"host": host, "online": False, "moonraker": False, "websocket": False}
    try:
        r = Moonraker(host, timeout=timeout).get("/printer/info") or {}
        info.update(online=True, moonraker=True, hostname=r.get("hostname", ""), klippy=r.get("state", ""))
    except CrealityError:
        pass
    if with_ws:
        snap = ws_snapshot(host, wait=min(2.5, timeout))
        if snap:
            code = snap.get("model", "")
            info.update(online=True, websocket=True, model_code=code, model=model_name(code),
                        name=(snap.get("hostname") or "").strip(), firmware=snap.get("modelVersion", ""))
    return info


def local_subnets(limit: int = 4) -> list:
    ips = set()
    try:
        for fam, _, _, _, addr in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(addr[0])
    except OSError:
        pass
    try:  # the address the OS would route LAN traffic from (no packet is sent)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    nets = []
    for ip in sorted(ips, key=lambda i: (not i.startswith("192.168."), i)):
        a = ipaddress.ip_address(ip)
        if a.is_private and not a.is_loopback and not a.is_link_local:
            net = ipaddress.ip_network(f"{ip}/24", strict=False)
            if net not in nets:
                nets.append(net)
    return nets[:limit]


def lan_scan(progress=None, timeout: float = 0.35) -> list:
    nets = local_subnets()
    hosts = [str(h) for n in nets for h in n.hosts()]
    hits, done = [], 0

    def check(h):
        for port in (WS_PORT, MOONRAKER_PORT):
            try:
                with socket.create_connection((h, port), timeout=timeout):
                    return h
            except OSError:
                pass
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=96) as ex:
        for res in ex.map(check, hosts):
            done += 1
            if progress and done % 16 == 0:
                progress(done, len(hosts))
            if res:
                hits.append(res)
    found = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for info in ex.map(lambda h: probe(h, 3.0), hits):
            if info["moonraker"] or info.get("model_code"):
                info["source"] = "LAN scan"
                found.append(info)
    return found


def remember_printer(cfg: dict, info: dict, make_default: bool = True) -> None:
    printers = cfg.setdefault("printers", {})
    entry = printers.setdefault(info["host"], {})
    for k in ("host", "name", "model", "model_code", "mac", "hostname"):
        if info.get(k):
            entry[k] = info[k]
    if make_default or not cfg.get("default"):
        cfg["default"] = info["host"]


def resolve_host(args, cfg: dict, cp) -> str:
    """cp may be a callable so Creality Print is only looked up when the config can't answer."""
    want = getattr(args, "printer", None) or os.environ.get("CREALITY_HOST")
    if not want and cfg.get("default"):
        return cfg["default"]
    if want and not any(c.isalpha() for c in want.replace(".", "")) and not cfg.get("printers"):
        return want  # a plain IP: nothing to look up
    if callable(cp):
        try:
            cp = cp()
        except CrealityError:
            cp = None
    printers = known_printers(cfg, cp)
    if want:
        for p in printers:  # allow a saved name instead of an IP
            if want.lower() in (str(p.get("name", "")).lower(), str(p.get("hostname", "")).lower()):
                return p["host"]
        return want
    if cfg.get("default"):
        return cfg["default"]
    if printers:
        return printers[0]["host"]
    raise CrealityError("no printer known yet", EXIT_OFFLINE, hint="Run `creality detect` (add --scan to search the network).")


def printer_label(cfg: dict, host: str) -> dict:
    p = (cfg.get("printers") or {}).get(host, {})
    return {"host": host, "name": p.get("name") or p.get("hostname") or "", "model": p.get("model", ""),
            "model_code": p.get("model_code", "")}


# --------------------------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------------------------

STATUS_OBJECTS = [
    "webhooks", "print_stats", "virtual_sdcard", "display_status", "extruder", "heater_bed",
    "temperature_sensor chamber_temp", "pause_resume", "idle_timeout", "filament_switch_sensor filament_sensor",
    "output_pin LED", "toolhead", "gcode_move",
]


def _f(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def gather_status(host: str, cfg: dict, use_ws: bool = True, ws_wait: float = 1.6) -> dict:
    mr = Moonraker(host, timeout=6)
    s = mr.query(STATUS_OBJECTS)
    snap = ws_snapshot(host, wait=ws_wait) if use_ws else {}
    ps, vsd, ds = s.get("print_stats", {}), s.get("virtual_sdcard", {}), s.get("display_status", {})
    hooks = s.get("webhooks", {})
    state = ps.get("state") or "unknown"
    phase = "printing" if state == "printing" else None
    ws_code = snap.get("state")
    try:
        ws_state = WS_STATES.get(int(ws_code)) if ws_code is not None else None
    except (TypeError, ValueError):
        ws_state = None
    idle_state = (s.get("idle_timeout") or {}).get("state")
    if state not in ("printing", "paused"):
        if ws_state in ACTIVE_STATES:
            state = ws_state
            phase = "preparing" if ws_state == "printing" else None
        elif not snap and idle_state == "Printing" and state == "standby" and (ps.get("filename") or "") == "":
            state, phase = "printing", "preparing"  # no websocket this poll: Klipper's idle timer says busy
        elif ws_state in ("cancelled", "complete", "error") and state == "standby" and snap.get("printFileName"):
            state = ws_state
    if hooks.get("state") and hooks["state"] != "ready":
        state = "klipper-" + hooks["state"]
    prog = _f(ds.get("progress"), 0) or _f(vsd.get("progress"), 0) or 0.0
    if not prog and snap.get("printProgress"):
        prog = _f(snap.get("printProgress"), 0) / 100
    info = ps.get("info") or {}
    layer = info.get("current_layer") or vsd.get("layer") or snap.get("layer") or None
    layers = info.get("total_layer") or vsd.get("layer_count") or snap.get("TotalLayer") or None
    elapsed = _f(ps.get("print_duration"))
    remaining, remaining_src = None, None
    if state in ACTIVE_STATES:
        left = _f(snap.get("printLeftTime"))
        if left and left > 0:
            remaining, remaining_src = left, "printer"
        elif prog > 0.01 and elapsed:
            remaining, remaining_src = elapsed * (1 - prog) / prog, "estimate"
    label = printer_label(cfg, host)
    if snap.get("hostname"):
        label["name"] = snap["hostname"].strip()
    if snap.get("model"):
        label["model_code"] = snap["model"]
        label["model"] = model_name(snap["model"])
    ext, bed = s.get("extruder", {}), s.get("heater_bed", {})
    chamber = s.get("temperature_sensor chamber_temp", {}).get("temperature")
    fil = s.get("filament_switch_sensor filament_sensor", {})
    led = s.get("output_pin LED", {})
    light = None
    if "lightSw" in snap:
        light = bool(snap.get("lightSw"))
    elif "value" in led:
        light = _f(led.get("value"), 0) > 0
    err = snap.get("err") or {}
    out = {
        "printer": label,
        "state": state,
        "message": ps.get("message") or hooks.get("state_message") if state.startswith("klipper-") else (ps.get("message") or ""),
        "file": (os.path.basename(snap.get("printFileName") or "") if phase == "preparing" and snap.get("printFileName")
                 else ps.get("filename") or os.path.basename(snap.get("printFileName") or "") or ""),
        "phase": phase,
        "printer_state_code": ws_code,
        "device_busy": (str(snap.get("deviceState")) == "1") if "deviceState" in snap else None,
        "klipper_idle_state": idle_state,
        "progress": round(prog * 100, 1),
        "layer": layer, "layers": layers,
        "elapsed_s": int(elapsed) if elapsed is not None else None,
        "remaining_s": int(remaining) if remaining is not None else None,
        "remaining_src": remaining_src,
        "eta": (dt.datetime.now() + dt.timedelta(seconds=remaining)).strftime("%H:%M") if remaining else None,
        "temps": {
            "nozzle": [_f(ext.get("temperature")), _f(ext.get("target"))],
            "bed": [_f(bed.get("temperature")), _f(bed.get("target"))],
            "chamber": [_f(chamber), _f(snap.get("targetBoxTemp"))],
        },
        "fans": {k: snap.get(src) for k, src in (("part", "modelFanPct"), ("case", "caseFanPct"), ("aux", "auxiliaryFanPct")) if src in snap},
        "speed_pct": snap.get("curFeedratePct") if snap else
        (round(_f(s.get("gcode_move", {}).get("speed_factor"), 1) * 100) if s.get("gcode_move", {}).get("speed_factor") else None),
        "speed": read_speed(snap) if snap else None,
        "speed_pending": pending_speed_for(host, ps.get("filename") or ""),
        "light": light,
        "filament_detected": fil.get("filament_detected") if fil.get("enabled", True) else None,
        "homed_axes": s.get("toolhead", {}).get("homed_axes", ""),
        "klippy": hooks.get("state", ""),
        "error": {"code": err.get("errcode"), "key": err.get("key"), "value": err.get("value")} if err.get("errcode") else None,
        "limits": {"nozzle": snap.get("maxNozzleTemp"), "bed": snap.get("maxBedTemp"), "chamber": snap.get("maxBoxTemp")},
        "time": dt.datetime.now().isoformat(timespec="seconds"),
    }
    return out


STATE_WORDS = {
    "printing": ("Printing...", "cyan"), "paused": ("Paused", "yellow"), "complete": ("Done", "green"),
    "cancelled": ("Cancelled", "yellow"), "error": ("Error", "red"), "standby": ("Idle", "grey"),
    "preparing": ("Preparing...", "cyan"), "pausing": ("Pausing...", "yellow"), "stopping": ("Stopping...", "yellow"),
    "resuming": ("Resuming...", "cyan"),
}


def status_line(st: Style, s: dict, width: int = 20) -> str:
    """The one-liner: `Printing... [42% Done] ▕████░░░░▏ layer 37/80 · 9m left (17:42) · 220/220°C 50/50°C`."""
    state = s["state"]
    word, colour = STATE_WORDS.get("preparing" if s.get("phase") == "preparing" else state, (state.capitalize(), "red"))
    t = s["temps"]
    temps = f"{(t['nozzle'][0] or 0):.0f}/{(t['nozzle'][1] or 0):.0f}°C {(t['bed'][0] or 0):.0f}/{(t['bed'][1] or 0):.0f}°C"
    if state in ACTIVE_STATES or state == "complete":
        pct = 100.0 if state == "complete" else s["progress"]
        parts = [st(word, colour, "bold"), st(f"[{pct:.0f}% Done]", "bold"), bar(st, pct, width)]
        if s.get("layer") and s.get("layers"):
            parts.append(f"layer {s['layer']}/{s['layers']}")
        if s.get("remaining_s") is not None and state != "complete":
            parts.append(st(f"{fmt_dur(s['remaining_s'])} left", "green") + (st(f" ({s['eta']})", "grey") if s.get("eta") else ""))
        parts.append(st(temps, "grey"))
        return " ".join(parts[:3]) + "  " + st(" · ", "grey").join(parts[3:])
    bits = [f"nozzle {(t['nozzle'][0] or 0):.0f}°C" + (f"→{t['nozzle'][1]:.0f}" if t['nozzle'][1] else ""),
            f"bed {(t['bed'][0] or 0):.0f}°C" + (f"→{t['bed'][1]:.0f}" if t['bed'][1] else "")]
    if state == "standby":
        bits.insert(0, "ready")
    if state in ("cancelled", "error") and s.get("file"):
        bits.append(s["file"])
    return st(word, colour, "bold") + st(" · ", "grey") + st(" · ".join(bits), "grey")


def render_status(st: Style, s: dict) -> str:
    p = s["printer"]
    title = " · ".join(x for x in (p.get("name"), p.get("model"), p.get("host")) if x)
    rule = st("─" * max(38, min(64, len(title) + 2)), "grey")
    lines = [st(" " + title, "bold"), " " + rule, " " + status_line(st, s, 24)]
    t = s["temps"]

    def row(k, v):
        lines.append(" " + st(f"{k:<9}", "grey") + v)

    if s.get("file"):
        row("File", s["file"])
    if s["state"] in ACTIVE_STATES:
        if s.get("layer") and s.get("layers"):
            row("Layer", f"{s['layer']} / {s['layers']}")
        tm = f"{fmt_dur(s.get('elapsed_s'))} elapsed"
        if s.get("remaining_s") is not None:
            tm += f" · {fmt_dur(s['remaining_s'])} left · done ~{s.get('eta')}"
        row("Time", tm)
    row("Nozzle", f"{(t['nozzle'][0] or 0):6.1f} / {(t['nozzle'][1] or 0):.0f} °C")
    row("Bed", f"{(t['bed'][0] or 0):6.1f} / {(t['bed'][1] or 0):.0f} °C")
    if t["chamber"][0] is not None:
        row("Chamber", f"{t['chamber'][0]:6.1f} °C" + (f" (target {t['chamber'][1]:.0f})" if t["chamber"][1] else ""))
    if s.get("filament_detected") is not None:
        row("Filament", st("loaded", "green") if s["filament_detected"] else st("not detected", "yellow"))
    extras = []
    if s.get("light") is not None:
        extras.append("light " + ("on" if s["light"] else "off"))
    if s.get("fans"):
        extras.append("fans " + " ".join(f"{k} {v}%" for k, v in s["fans"].items()))
    if s.get("speed"):
        extras.append("speed " + s["speed"]["label"])
    elif s.get("speed_pct") and s["speed_pct"] != 100:
        extras.append(f"speed {s['speed_pct']}%")
    pend = s.get("speed_pending")
    if pend and pend.get("status") == "waiting":
        extras.append(st(f"→ {SPEED_LABELS.get(pend['name'], pend['name'])} once calibration is done", "cyan"))
    if extras:
        row("Other", " · ".join(extras))
    if s.get("error"):
        row("Error", st(f"{s['error'].get('code')} {s['error'].get('value') or ''}".strip(), "red"))
    if s.get("message"):
        row("Message", s["message"])
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------
# Slicing with Creality Print's engine
# --------------------------------------------------------------------------------------------

class Slicer:
    KINDS = ("machine", "process", "filament")

    def __init__(self, cp: dict):
        self.cp = cp
        self._idx: dict = {}

    def _dirs(self, kind: str) -> list:
        dirs = [os.path.join(self.cp["profiles"], kind)]
        data = self.cp.get("data")
        if data:  # the user's own presets saved in Creality Print
            dirs += glob.glob(os.path.join(data, "user", "*", kind))
        return [d for d in dirs if os.path.isdir(d)]

    def index(self, kind: str) -> dict:
        if kind not in self._idx:
            idx = {}
            for d in self._dirs(kind):
                user = os.sep + "user" + os.sep in d
                for path in glob.glob(os.path.join(d, "*.json")):
                    try:
                        with open(path, encoding="utf-8") as f:
                            data = json.load(f)
                    except (OSError, ValueError):
                        continue
                    if not isinstance(data, dict):
                        continue
                    name = data.get("name") or os.path.splitext(os.path.basename(path))[0]
                    if user or name not in idx:
                        idx[name] = {"path": path, "data": data, "user": user}
            self._idx[kind] = idx
        return self._idx[kind]

    def flatten(self, kind: str, name: str) -> dict:
        idx, chain, seen, n = self.index(kind), [], set(), name
        while n:
            if n in seen:
                raise CrealityError(f"profile inheritance loop at '{n}'")
            seen.add(n)
            if n not in idx:
                raise CrealityError(f"{kind} profile '{n}' not found (needed by '{name}')")
            chain.append(idx[n]["data"])
            n = idx[n]["data"].get("inherits")
        out = {}
        for d in reversed(chain):
            out.update(d)
        out.pop("inherits", None)
        out["name"] = name
        out["from"] = "system"
        return out

    def names(self, kind: str, model: str | None = None, nozzle: str | None = None, instantiable=True) -> list:
        res = []
        for name, e in self.index(kind).items():
            d = e["data"]
            if instantiable and str(d.get("instantiation", "true")).lower() == "false":
                continue
            if model and kind != "machine":
                target = f"Creality {model} {nozzle} nozzle" if nozzle else f"Creality {model}"
                comp = d.get("compatible_printers") or []
                if isinstance(comp, str):
                    comp = [comp]
                if comp and not any(c == target or (not nozzle and c.startswith(target + " ")) for c in comp) \
                        and not name.endswith(f"@Creality {model} {nozzle} nozzle"):
                    continue
                if not comp and f"@Creality {model} " not in name and not e["user"]:
                    continue
            elif model and kind == "machine" and not name.startswith(f"Creality {model} "):
                continue
            res.append(name)
        return sorted(res)

    def pick(self, kind: str, wanted: str | None, model: str, nozzle: str, default: str | None = None) -> str:
        idx = self.index(kind)
        tries = []
        if wanted:
            tries += [wanted, f"{wanted} @Creality {model} {nozzle} nozzle"]
        if default:
            tries.append(default)
        for t in tries:
            if t in idx:
                return t
        if wanted:
            cands = [n for n in self.names(kind, model, nozzle) if wanted.lower() in n.lower()]
            if len(cands) == 1:
                return cands[0]
            if cands:
                exact = [c for c in cands if c.lower().startswith(wanted.lower() + " @")]
                if len(exact) == 1:
                    return exact[0]
                raise CrealityError(f"'{wanted}' matches several {kind} profiles: " + "; ".join(cands[:12]), EXIT_USAGE)
        raise CrealityError(f"no {kind} profile matches '{wanted or default}' for the {model} {nozzle}",
                            EXIT_USAGE, hint=f"List them with `creality profiles {kind} --model \"{model}\"`.")

    @staticmethod
    def _set(cfg: dict, key: str, value):
        cur = cfg.get(key)
        if isinstance(cur, list):
            cfg[key] = [str(value)] * max(1, len(cur))
        else:
            cfg[key] = str(value)

    def slice(self, models: list, out_dir: str, model: str = "K2", nozzle: str = "0.4", layer: float | None = None,
              filament: str | None = None, process: str | None = None, overrides: dict | None = None,
              timeout: float = 900, keep_project_settings: bool = False, log=None, thumbnails: bool = True,
              color: str | None = None, copies: int = 1, scale: float = 100.0) -> dict:
        for m in models:
            if not os.path.isfile(m):
                raise CrealityError(f"model file not found: {m}", EXIT_USAGE)
            if os.path.splitext(m)[1].lower() not in (".stl", ".3mf", ".obj", ".step", ".stp", ".amf"):
                raise CrealityError(f"can't slice {os.path.basename(m)}: use .stl, .3mf, .obj, .amf (or .step)", EXIT_USAGE)
        nozzle = f"{float(nozzle):.1f}"
        machine_name = self.pick("machine", f"Creality {model} {nozzle} nozzle", model, nozzle)
        machine = self.flatten("machine", machine_name)
        chosen_proc = selected_presets(self.cp)["process"]
        if process:
            process_name = self.pick("process", process, model, nozzle)
        elif not layer and chosen_proc in self.names("process", model, nozzle):
            process_name = chosen_proc  # Creality Print's current process preset
        else:
            lh = layer or 0.20
            procs = [n for n in self.names("process", model, nozzle) if re.match(r"^\d\.\d\dmm Standard @", n)]
            if not procs:
                raise CrealityError(f"no process profiles for the {model} {nozzle} nozzle")
            process_name = min(procs, key=lambda n: abs(float(n[:4]) - lh))
        proc = self.flatten("process", process_name)
        default_fil = (machine.get("default_filament_profile") or [""])
        default_fil = default_fil[0] if isinstance(default_fil, list) else default_fil
        chosen = selected_presets(self.cp)
        if not filament and chosen["filament"] in self.names("filament", model, nozzle):
            default_fil = chosen["filament"]  # what the user has picked in Creality Print
        filament_name = self.pick("filament", filament, model, nozzle, default=default_fil or None)
        fil = self.flatten("filament", filament_name)

        if layer:
            proc["layer_height"] = f"{layer:g}"
        applied = {}
        for key, val in (overrides or {}).items():
            target = next((c for c in (proc, fil, machine) if key in c), proc)
            self._set(target, key, val)
            applied[key] = val

        work = tempfile.mkdtemp(prefix="creality_slice_")
        try:
            paths = {}
            for kind, data in (("machine", machine), ("process", proc), ("filament", fil)):
                paths[kind] = os.path.join(work, f"{kind}.json")
                with open(paths[kind], "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=1)
            # Mesh-only 3MFs (e.g. from OpenSCAD/trimesh) trip Creality's CLI ("Filament nozzle mapping is
            # incomplete"), so they go in as one STL with the plate layout kept. Real slicer projects go in as they are.
            inputs, converted = [], []
            for m in models:
                if m.lower().endswith((".step", ".stp")):
                    stl = os.path.join(work, os.path.splitext(os.path.basename(m))[0] + ".stl")
                    step_to_stl(m, stl)
                    inputs.append(stl)
                    converted.append(os.path.basename(m))
                elif m.lower().endswith(".3mf") and not threemf_is_project(m):
                    stl = os.path.join(work, os.path.splitext(os.path.basename(m))[0] + ".stl")
                    threemf_to_stl(m, stl)
                    inputs.append(stl)
                    converted.append(os.path.basename(m))
                else:
                    inputs.append(os.path.abspath(m))
            use_project = keep_project_settings and all(m.lower().endswith(".3mf") and threemf_is_project(m) for m in models)
            def finish_inputs(inputs, project, tag):
                if scale and abs(scale - 100.0) > 1e-6:
                    if project:
                        raise CrealityError("--scale can't be combined with --project-settings", EXIT_USAGE)
                    scaled = []
                    for i, path in enumerate(inputs):
                        tris = read_mesh(path, max_tris=10 ** 9)
                        if not tris:
                            raise CrealityError(f"--scale works on STL/OBJ/3MF, not {os.path.basename(path)}", EXIT_USAGE)
                        f = scale / 100.0
                        out = os.path.join(work, f"scaled_{tag}{i}_" + os.path.splitext(os.path.basename(path))[0] + ".stl")
                        write_stl(out, [tuple(tuple(c * f for c in v) for v in t) for t in tris])
                        scaled.append(out)
                    inputs = scaled
                if copies and copies > 1:
                    if project:
                        raise CrealityError("--copies can't be combined with --project-settings", EXIT_USAGE)
                    inputs = inputs * int(copies)  # the slicer arranges the copies on the plate
                return inputs

            t0 = time.time()
            rc, log_text, gdir = self._run(work, paths, finish_inputs(inputs, use_project, "a"), use_project, timeout, "a")
            fallback_used = False
            if rc != 0 and any(m.lower().endswith(".3mf") and threemf_is_project(m) for m in models):
                fallback_used = True
                inputs = []  # a project the CLI can't map: fall back to its geometry
                for m in models:
                    if m.lower().endswith(".3mf"):
                        stl = os.path.join(work, os.path.splitext(os.path.basename(m))[0] + ".stl")
                        threemf_to_stl(m, stl)
                        inputs.append(stl)
                        converted.append(os.path.basename(m))
                    else:
                        inputs.append(os.path.abspath(m))
                inputs = finish_inputs(inputs, False, "b")
                rc, log_text, gdir = self._run(work, paths, inputs, False, timeout, "b")
            took = time.time() - t0
            plates = sorted(glob.glob(os.path.join(gdir, "plate_*.gcode")),
                            key=lambda p: int(re.findall(r"\d+", os.path.basename(p))[0]))
            if rc != 0 or not plates:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                keep = os.path.join(CONFIG_DIR, "last_slice.log")
                with open(keep, "w", encoding="utf-8") as f:
                    f.write(log_text)
                why = re.findall(r"got error when validate: (.+)", log_text)
                lines = [ln.split("]   ")[-1] for ln in log_text.splitlines()
                         if re.search(r"invalid|error:|fail|exceed|outside|empty|cannot|not support", ln, re.I)
                         and "memory info" not in ln and "Slic3r::" not in ln and "crealityprint_main" not in ln]
                detail = why[-1] if why else ("; ".join(lines[-4:]) if lines else "no output")
                meaning = SLICER_ERRORS.get(rc, f"exit {rc}")
                raise CrealityError(f"slicing failed: {meaning}: {detail}",
                                    hint=f"Does the model fit the bed and is it a closed mesh? Slicer log: {keep}")
            os.makedirs(out_dir, exist_ok=True)
            stem = os.path.splitext(os.path.basename(models[0]))[0] + ("_and_more" if len(models) > 1 else "")
            ftype = (fil.get("filament_type") or ["PLA"])
            ftype = ftype[0] if isinstance(ftype, list) else ftype
            pngs, thumb_note = {}, None
            if thumbnails:
                try:
                    tris = [t for path in dict.fromkeys(inputs) for t in read_mesh(path)]
                    rgb = _hex_rgb(color) if color else _hex_rgb(fil.get("filament_colour") or fil.get("default_filament_colour"))
                    sizes = [tuple(int(v) for v in re.findall(r"\d+", sz)[:2])
                             for sz in str(machine.get("thumbnails") or "96x96,300x300").split(",") if re.search(r"\d+x\d+", sz)]
                    if tris:
                        pngs = {(w, h): render_thumbnail(tris, w, rgb) for w, h in sizes or [(96, 96), (300, 300)]}
                except Exception as e:  # noqa: BLE001 - a thumbnail must never break a slice
                    thumb_note = f"thumbnail skipped: {e}"
            results = []
            for i, plate in enumerate(plates, 1):
                if pngs:
                    embed_thumbnails(plate, pngs)
                stats = gcode_stats(plate)
                dur = fmt_compact_dur(stats.get("time_s"))
                name = f"{stem}{'_plate' + str(i) if len(plates) > 1 else ''}_{ftype}_{dur}.gcode"
                dest = os.path.normpath(os.path.join(out_dir, name))
                shutil.move(plate, dest)
                stats.update(path=dest, name=name, thumbnails=[f"{w}x{h}" for w, h in pngs])
                if thumb_note:
                    stats["note"] = thumb_note
                results.append(stats)
            notes = []
            if fallback_used:
                notes.append("the 3MF project's own slicer settings couldn't be used here; its geometry was sliced with "
                             "the K2 profiles instead")
            return {"ok": True, "plates": results, "seconds": round(took, 1), "machine": machine_name,
                    "process": process_name, "filament": filament_name, "overrides": applied,
                    "converted_3mf": converted, "converted": converted, "notes": notes}
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _run(self, work: str, paths: dict, inputs: list, use_project: bool, timeout: float, tag: str):
        gdir = os.path.join(work, "out_" + tag)
        os.makedirs(gdir, exist_ok=True)
        cmd = [self.cp["exe"], "--cli", "--slice", "0", "--outputdir", gdir, "--need-gcode-file"]
        if any(str(i).lower().endswith(".3mf") for i in inputs):
            cmd.append("--allow-newer-file")
        if not use_project:
            cmd += ["--load-settings", f"{paths['machine']};{paths['process']}", "--load-filaments", paths["filament"]]
        cmd += inputs
        logpath = os.path.join(work, f"slicer_{tag}.log")
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW: no console flash
        with open(logpath, "w", encoding="utf-8", errors="replace") as logf:
            try:
                rc = subprocess.run(cmd, stdout=logf, stderr=subprocess.STDOUT, timeout=timeout,
                                    creationflags=flags, cwd=self.cp["root"]).returncode
            except subprocess.TimeoutExpired:
                raise CrealityError(f"slicer timed out after {timeout:.0f}s")
            except OSError as e:
                raise CrealityError(f"could not run Creality Print's slicer: {e}", EXIT_NO_APP)
        if rc > 0x7FFFFFFF:  # Windows hands negative exit codes back unsigned
            rc -= 1 << 32
        with open(logpath, encoding="utf-8", errors="replace") as f:
            return rc, f.read(), gdir


# --------------------------------------------------------------------------------------------
# Thumbnails: the headless slicer writes none, so the K2 screen would show a blank tile.
# We render the mesh ourselves (isometric, flat shaded) and embed PNGs like Creality Print does.
# --------------------------------------------------------------------------------------------

def read_mesh(path: str, max_tris: int = 400_000) -> list:
    """Triangles [(a, b, c), ...] from STL (binary/ASCII), OBJ or 3MF. Decimated by stride above max_tris."""
    ext = os.path.splitext(path)[1].lower()
    tris = []
    if ext == ".3mf":
        tmp = tempfile.mkdtemp(prefix="creality_thumb_")
        try:
            stl = os.path.join(tmp, "m.stl")
            threemf_to_stl(path, stl)
            return read_mesh(stl, max_tris)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if ext == ".obj":
        verts = []
        with open(path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                if ln.startswith("v "):
                    verts.append(tuple(float(x) for x in ln.split()[1:4]))
                elif ln.startswith("f "):
                    idx = [int(tok.split("/")[0]) for tok in ln.split()[1:]]
                    idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
                    for k in range(1, len(idx) - 1):
                        tris.append((verts[idx[0]], verts[idx[k]], verts[idx[k + 1]]))
    elif ext == ".stl":
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(84)
            n = struct.unpack("<I", head[80:84])[0] if len(head) == 84 else 0
            if len(head) == 84 and 84 + n * 50 == size:
                step = max(1, n // max_tris)
                data = f.read()
                unpack = struct.Struct("<12x9f2x").unpack_from
                for i in range(0, n, step):
                    v = unpack(data, i * 50)
                    tris.append((v[0:3], v[3:6], v[6:9]))
                return tris
        with open(path, encoding="utf-8", errors="replace") as f:
            pts = [tuple(float(x) for x in ln.split()[1:4]) for ln in f if ln.strip().startswith("vertex")]
        tris = [tuple(pts[i:i + 3]) for i in range(0, len(pts) - 2, 3)]
    else:
        return []
    if len(tris) > max_tris:
        tris = tris[:: len(tris) // max_tris + 1]
    return tris


def _png_bytes(w: int, h: int, rgba: bytes) -> bytes:
    import zlib

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\0" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _project(tris: list, color: tuple):
    """Iso view from front-left-above. Returns [(depth, [(sx, sy)*3], rgb)] and the 2D bounds."""
    import math
    cam = (-1.0, -1.25, 1.05)
    ln = math.sqrt(sum(c * c for c in cam))
    fwd = tuple(-c / ln for c in cam)                     # looking direction
    right = (fwd[1], -fwd[0], 0.0)
    rl = math.hypot(right[0], right[1])
    right = (right[0] / rl, right[1] / rl, 0.0)
    up = (right[1] * fwd[2] - right[2] * fwd[1], right[2] * fwd[0] - right[0] * fwd[2], right[0] * fwd[1] - right[1] * fwd[0])
    light = (-0.45, -0.55, 0.70)
    ll = math.sqrt(sum(c * c for c in light))
    light = tuple(c / ll for c in light)
    lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    base = (62, 64, 70) if lum < 50 else color             # black PLA: charcoal so the shading still reads
    out, xs, ys = [], [], []
    for a, b, c in tris:
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        nl = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nl == 0:
            continue
        nx, ny, nz = nx / nl, ny / nl, nz / nl
        if nx * fwd[0] + ny * fwd[1] + nz * fwd[2] > 0.02:  # back face
            continue
        lam = max(0.0, nx * light[0] + ny * light[1] + nz * light[2])
        k = 0.5 + 0.8 * lam
        rgb = tuple(min(255, int(ch * k + 18 * lam)) for ch in base)
        pts = []
        depth = 0.0
        for p in (a, b, c):
            sx = p[0] * right[0] + p[1] * right[1] + p[2] * right[2]
            sy = -(p[0] * up[0] + p[1] * up[1] + p[2] * up[2])
            depth += p[0] * fwd[0] + p[1] * fwd[1] + p[2] * fwd[2]
            pts.append((sx, sy))
            xs.append(sx)
            ys.append(sy)
        out.append((depth / 3, pts, rgb))
    if not xs:
        return [], (0, 0, 1, 1)
    return out, (min(xs), min(ys), max(xs), max(ys))


def render_thumbnail(tris: list, size: int, color=(0, 0, 0), margin: float = 0.06) -> bytes:
    """PNG bytes (RGBA, transparent background) of the mesh, size x size."""
    faces, (x0, y0, x1, y1) = _project(tris, color)
    scale_px = size * (1 - 2 * margin) / max(x1 - x0, y1 - y0, 1e-6)
    ox = (size - (x1 - x0) * scale_px) / 2 - x0 * scale_px
    oy = (size - (y1 - y0) * scale_px) / 2 - y0 * scale_px
    faces.sort(key=lambda f: -f[0])                        # far to near
    try:
        from PIL import Image, ImageDraw  # type: ignore
        ss = 3                                             # supersample for smooth edges
        img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        for _, pts, rgb in faces:
            d.polygon([((x * scale_px + ox) * ss, (y * scale_px + oy) * ss) for x, y in pts], fill=rgb + (255,))
        img = img.resize((size, size), Image.LANCZOS)
        import io
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except ImportError:
        pass
    # pure-Python fallback: scanline fill, painter's order
    px = bytearray(size * size * 4)
    for _, pts, rgb in faces:
        p = [(x * scale_px + ox, y * scale_px + oy) for x, y in pts]
        ymin = max(0, int(min(q[1] for q in p)))
        ymax = min(size - 1, int(max(q[1] for q in p)))
        col = bytes(rgb) + b"\xff"
        for y in range(ymin, ymax + 1):
            yc = y + 0.5
            xs = []
            for i in range(3):
                (xa, ya), (xb, yb) = p[i], p[(i + 1) % 3]
                if (ya <= yc < yb) or (yb <= yc < ya):
                    xs.append(xa + (yc - ya) * (xb - xa) / (yb - ya))
            if len(xs) >= 2:
                xa, xb = max(0, int(min(xs) + 0.5)), min(size, int(max(xs) + 0.5))
                if xb > xa:
                    px[(y * size + xa) * 4:(y * size + xb) * 4] = col * (xb - xa)
    return _png_bytes(size, size, bytes(px))


def embed_thumbnails(gcode_path: str, pngs: dict) -> None:
    """Insert `; thumbnail begin WxH LEN` blocks (Creality Print's layout) after the header block."""
    blocks = []
    for (w, h), data in pngs.items():
        b64 = base64.b64encode(data).decode()
        lines = "\n".join("; " + b64[i:i + 78] for i in range(0, len(b64), 78))
        blocks.append(f"; THUMBNAIL_BLOCK_START\n\n;\n; thumbnail begin {w}x{h} {len(b64)}\n{lines}\n"
                      f"; thumbnail end\n; THUMBNAIL_BLOCK_END\n\n")
    insert = "\n" + "".join(blocks)
    tmp = gcode_path + ".thumb"
    with open(gcode_path, "rb") as src, open(tmp, "wb") as dst:
        head = src.read(256 * 1024)
        marker = b"; HEADER_BLOCK_END\n"
        cut = head.find(marker)
        if b"; thumbnail begin" in head:
            dst.write(head)                                 # already has thumbnails: leave as is
        elif cut >= 0:
            cut += len(marker)
            dst.write(head[:cut] + insert.encode() + head[cut:])
        else:
            dst.write(insert.lstrip("\n").encode() + head)
        shutil.copyfileobj(src, dst, 1024 * 1024)
    os.replace(tmp, gcode_path)


def gcode_thumbnails(path: str) -> dict:
    """{(w, h): png_bytes} embedded in a G-code file."""
    with open(path, "rb") as f:
        head = f.read(512 * 1024).decode("utf-8", "replace")
    out = {}
    for m in re.finditer(r"; thumbnail begin (\d+)x(\d+) \d+\n(.*?); thumbnail end", head, re.S):
        try:
            out[(int(m.group(1)), int(m.group(2)))] = base64.b64decode("".join(ln[2:] for ln in m.group(3).splitlines()))
        except ValueError:
            pass
    return out


def _hex_rgb(value) -> tuple:
    v = value[0] if isinstance(value, list) and value else value
    m = re.match(r"#?([0-9a-fA-F]{6})", str(v or ""))
    return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if m else (0, 0, 0)


# Creality Print CLI error codes (same family as Bambu Studio / OrcaSlicer).
SLICER_ERRORS = {
    -1: "environment error", -2: "invalid parameters", -3: "file not found", -5: "invalid printer technology",
    -6: "unsupported operation", -8: "scale-to-fit failed", -12: "out of memory", -13: "3MF machine change not supported",
    -14: "printer in the 3MF is not supported", -15: "process not compatible with this printer", -16: "invalid values in the 3MF",
    -18: "printable area reduced", -19: "auto-arrange failed (does it fit the bed?)", -20: "auto-orient failed",
    -22: "file version not supported", -24: "3MF made by a newer or different slicer version",
    -50: "no printable objects", -51: "validation failed",
    -52: "objects partly outside the printable area", -100: "slicing error", -101: "G-code path conflicts",
}
_3MF_UNITS = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}


def step_to_stl(path: str, out_path: str, tolerance: float = 0.05) -> None:
    """Tessellate a STEP file (Creality Print's command line can't read STEP). Needs OCP (cadquery-ocp)."""
    try:
        from OCP.STEPControl import STEPControl_Reader  # type: ignore
        from OCP.IFSelect import IFSelect_RetDone  # type: ignore
        from OCP.BRepMesh import BRepMesh_IncrementalMesh  # type: ignore
        from OCP.StlAPI import StlAPI_Writer  # type: ignore
    except ImportError:
        raise CrealityError("Creality Print's command line can't read STEP files", EXIT_USAGE,
                            hint="Export the part as STL or 3MF (or `pip install cadquery-ocp` to let the CLI convert it).")
    reader = STEPControl_Reader()
    if reader.ReadFile(path) != IFSelect_RetDone:
        raise CrealityError(f"could not read the STEP file {os.path.basename(path)}", EXIT_USAGE)
    reader.TransferRoots()
    shape = reader.OneShape()
    BRepMesh_IncrementalMesh(shape, tolerance, False, 0.25, True)
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    if not writer.Write(shape, out_path) or not os.path.isfile(out_path):
        raise CrealityError(f"could not convert {os.path.basename(path)} to a mesh", EXIT_USAGE)


def threemf_is_project(path: str) -> bool:
    """True for a slicer project (Creality Print / Orca / Bambu), False for a plain mesh-only 3MF."""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            return any(n.lower().startswith("metadata/") and n.lower().endswith(".config") for n in z.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


def threemf_to_stl(path: str, out_path: str) -> int:
    """Flatten every printable build item of a 3MF (components and transforms included) into one binary STL.

    Keeps the plate layout exactly as designed. Returns the triangle count."""
    import zipfile
    import xml.etree.ElementTree as ET

    def mat(s):
        v = [float(x) for x in (s or "").split()] if s else [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]
        return [v[0:3], v[3:6], v[6:9], v[9:12]]  # rows; p' = [x y z 1] * M

    def mul(a, b):  # (4x3 affine a) then (4x3 affine b)
        r = [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
        t = [sum(a[3][k] * b[k][j] for k in range(3)) + b[3][j] for j in range(3)]
        return r + [t]

    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise CrealityError(f"not a readable 3MF: {e}", EXIT_USAGE)
    root_model = "3D/3dmodel.model"
    try:
        for rel in ET.fromstring(z.read("_rels/.rels")):
            if rel.get("Type", "").endswith("/3dmodel") and rel.get("Target"):
                root_model = rel.get("Target").lstrip("/")
    except (KeyError, ET.ParseError):
        pass
    cache = {}

    def load(mpath):
        if mpath not in cache:
            try:
                root = ET.fromstring(z.read(mpath))
            except KeyError:
                raise CrealityError(f"3MF part missing: {mpath}", EXIT_USAGE)
            ns = root.tag[1:].split("}")[0] if root.tag.startswith("{") else ""
            q = (lambda t: f"{{{ns}}}{t}") if ns else (lambda t: t)
            scale = _3MF_UNITS.get(root.get("unit", "millimeter"), 1.0)
            objs = {}
            res = root.find(q("resources"))
            for obj in (res.findall(q("object")) if res is not None else []):
                mesh = obj.find(q("mesh"))
                if mesh is not None:
                    vs = [(float(v.get("x")) * scale, float(v.get("y")) * scale, float(v.get("z")) * scale)
                          for v in mesh.find(q("vertices"))]
                    ts = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))) for t in mesh.find(q("triangles"))]
                    objs[obj.get("id")] = ("mesh", vs, ts)
                else:
                    comps = []
                    ce = obj.find(q("components"))
                    for c in (ce if ce is not None else []):
                        p = next((v.lstrip("/") for k, v in c.attrib.items() if k.endswith("}path") or k == "path"), None)
                        comps.append((c.get("objectid"), mat(c.get("transform")), p))
                    objs[obj.get("id")] = ("comp", comps)
            build = []
            be = root.find(q("build"))
            for item in (be if be is not None else []):
                if item.get("printable", "1") in ("0", "false"):
                    continue
                p = next((v.lstrip("/") for k, v in item.attrib.items() if k.endswith("}path") or k == "path"), None)
                build.append((item.get("objectid"), mat(item.get("transform")), p))
            cache[mpath] = (objs, build)
        return cache[mpath]

    tris = []

    def emit(mpath, oid, m, depth=0):
        if depth > 16:
            raise CrealityError("3MF component nesting too deep", EXIT_USAGE)
        objs, _ = load(mpath)
        if oid not in objs:
            raise CrealityError(f"3MF references a missing object {oid}", EXIT_USAGE)
        o = objs[oid]
        if o[0] == "mesh":
            (r0, r1, r2, t) = m
            pts = [(x * r0[0] + y * r1[0] + zz * r2[0] + t[0], x * r0[1] + y * r1[1] + zz * r2[1] + t[1],
                    x * r0[2] + y * r1[2] + zz * r2[2] + t[2]) for x, y, zz in o[1]]
            tris.extend((pts[a], pts[b], pts[c]) for a, b, c in o[2])
        else:
            for cid, cm, cp in o[1]:
                emit(cp or mpath, cid, mul(cm, m), depth + 1)

    _, build = load(root_model)
    for oid, m, p in build:
        emit(p or root_model, oid, m)
    if not tris:
        raise CrealityError("the 3MF has no printable objects", EXIT_USAGE)
    write_stl(out_path, tris, b"creality-cli 3mf->stl")
    return len(tris)


def write_stl(path: str, tris: list, header: bytes = b"creality-cli") -> None:
    """Binary STL with real face normals.

    Creality Print decides "ASCII or binary?" by looking for bytes above 127. A binary file with zero normals and
    round coordinates (10.0, 12.0 ...) has none, gets read as ASCII and fails to load, so the header carries a
    0xFF marker and the normals are written out."""
    with open(path, "wb") as f:
        f.write((header[:78] + b" \xff").ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        pack = struct.Struct("<12fH").pack
        for a, b, c in tris:
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            ln = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
            f.write(pack(nx / ln, ny / ln, nz / ln, *a, *b, *c, 0))


def gcode_stats(path: str) -> dict:
    """Read the slicer's header/footer: time, filament, layers, bounding box, printer model."""
    st = {}
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(64 * 1024).decode("utf-8", "replace")
        if size > 64 * 1024:
            f.seek(max(0, size - 96 * 1024))
        tail = f.read().decode("utf-8", "replace")
    text = head + "\n" + tail

    def grab(pattern, conv=str):
        m = re.search(pattern, text, re.M)
        if not m:
            return None
        try:
            return conv(m.group(1).strip())
        except ValueError:
            return None
    st["time_s"] = parse_dur(grab(r"^; estimated printing time.*?=\s*(.+)$") or grab(r"^;TIME:(\d+)$") and grab(r"^;TIME:(\d+)$") + "s")
    st["filament_g"] = grab(r"^; total filament used \[g\]\s*=\s*([\d.]+)", float) or grab(r"^; filament used \[g\]\s*=\s*([\d.]+)", float)
    st["filament_m"] = round((grab(r"^; filament used \[mm\]\s*=\s*([\d.]+)", float) or 0) / 1000, 2) or None
    st["layers"] = grab(r"^; total layer number:\s*(\d+)", int)
    st["printer_model"] = grab(r"^; printer_model = (.+)$")
    st["filament_type"] = grab(r"^; filament_type = (.+)$")
    st["layer_height"] = grab(r"^; layer_height = ([\d.]+)", float)
    st["nozzle"] = grab(r"^; nozzle_diameter = ([\d.]+)", float)
    st["slicer"] = grab(r"^; generated by (.+?) on ")
    box = grab(r"^; OBJECTS_BOUNDING = (.+)$")
    if box:
        try:
            st["bbox"] = [float(x) for x in box.split(",")]
        except ValueError:
            pass
    st["size"] = size
    return st


def remote_gcode_stats(mr: "Moonraker", name: str) -> dict:
    """Header/footer stats of a G-code file on the printer, read with two small range requests."""
    url = f"{mr.base}/server/files/gcodes/{urllib.parse.quote(name)}"
    chunks = []
    for rng in ("bytes=0-65535", "bytes=-98304"):
        try:
            req = urllib.request.Request(url, headers={"Range": rng})
            with urllib.request.urlopen(req, timeout=15) as r:
                chunks.append(r.read(200 * 1024))
        except (urllib.error.URLError, OSError, http.client.HTTPException):
            pass
    st = {"time_s": time_from_name(name)}
    if chunks:
        tmp = tempfile.NamedTemporaryFile("wb", suffix=".gcode", delete=False)
        try:
            tmp.write(b"\n".join(chunks))
            tmp.close()
            got = gcode_stats(tmp.name)
            st.update({k: v for k, v in got.items() if v is not None and k != "size"})
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    return st


def time_from_name(name: str):
    m = re.search(r"_(\d+[dhms](?:\d+[dhms])*)\.gcode$", name)
    return parse_dur(m.group(1)) if m else None


# --------------------------------------------------------------------------------------------
# Command plumbing
# --------------------------------------------------------------------------------------------

class Ctx:
    def __init__(self, args):
        self.args = args
        self.st = make_style(args)
        self.cfg = load_config()
        self.json = bool(getattr(args, "json", False))
        self._cp = None

    @property
    def cp(self) -> dict:
        if self._cp is None:
            self._cp = require_creality_print(self.st, interactive=not self.json)
        return self._cp

    def host(self) -> str:
        if getattr(self, "_host", None):
            return self._host
        h = resolve_host(self.args, self.cfg, lambda: self.cp)
        explicit = getattr(self.args, "printer", None) or os.environ.get("CREALITY_HOST")
        if not explicit and not port_open(h, MOONRAKER_PORT, 1.2) and not port_open(h, WS_PORT, 0.8):
            h = self._rediscover(h) or h  # DHCP may have moved it; still offline -> the command reports it
        self._host = h
        return h

    def _rediscover(self, old: str) -> str | None:
        """The saved printer stopped answering: look for it on the LAN (same name/model) and remember the new IP."""
        saved = (self.cfg.get("printers") or {}).get(old, {})
        self.warn(f"printer not answering at {old}; searching the network…")
        found = lan_scan()
        if not found:
            return None
        def same(f):
            if saved.get("name"):  # a named printer must come back under the same name
                return f.get("name") == saved.get("name")
            if saved.get("hostname"):
                return f.get("hostname") == saved.get("hostname")
            return bool(saved.get("model_code")) and f.get("model_code") == saved.get("model_code")
        match = [f for f in found if same(f)]
        if len(match) != 1:
            if found:
                self.warn("found " + ", ".join(f"{f.get('name') or '?'} at {f['host']}" for f in found)
                          + " but none is clearly the saved printer; use --printer or `creality detect`")
            return None
        if not match:
            return None
        new = match[0]
        new.setdefault("mac", saved.get("mac", ""))
        remember_printer(self.cfg, new, make_default=True)
        if old in (self.cfg.get("printers") or {}) and old != new["host"]:
            self.cfg["printers"].pop(old, None)
        save_config(self.cfg)
        self.warn(f"found {new.get('name') or new.get('model') or 'the printer'} at {new['host']} (saved)")
        return new["host"]

    def emit(self, obj):
        print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))

    def say(self, text="", file=None):
        if not self.json:
            print(self.st.t(text) if not self.st.color else text, file=file or sys.stdout, flush=True)

    def ok(self, text):
        self.say(self.st("✓ ", "green") + text)

    def warn(self, text):
        if not self.json:
            sys.stdout.flush()
            print(self.st("! ", "yellow") + text, file=sys.stderr, flush=True)

    def confirm(self, question: str) -> None:
        """Gate for anything that moves/heats the printer or deletes data."""
        if getattr(self.args, "yes", False):
            return
        if self.json or not sys.stdin.isatty():
            raise CrealityError(f"not confirmed: {question}", EXIT_REFUSED,
                                hint="Ask the user first, then re-run with --yes.")
        try:
            ans = input(self.st(question + " [y/N] ", "yellow")).strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes", "j", "ja"):
            raise CrealityError("cancelled, nothing was changed", EXIT_REFUSED)

    def progress(self, label: str):
        last = [0.0]

        def cb(done, total):
            if self.json or not sys.stdout.isatty():
                return
            now = time.time()
            if now - last[0] < 0.1 and done < total:
                return
            last[0] = now
            pct = 100.0 * done / total if total else 0
            sys.stdout.write(f"\r{label} {bar(self.st, pct, 24)} {pct:5.1f}%  {fmt_size(done)} / {fmt_size(total)}")
            if done >= total:
                sys.stdout.write("\n")
            sys.stdout.flush()
        return cb


def find_remote(mr: Moonraker, wanted: str, strict: bool = False) -> str:
    """A file on the printer. strict (used with --yes): exact name only, so nothing unexpected gets started/deleted."""
    files = mr.files()
    names = [f["path"] for f in files]
    if wanted in names:
        return wanted
    low = wanted.lower()
    exact = [n for n in names if n.lower() == low or n.lower() == low + ".gcode"]
    if exact:
        return exact[0]
    hits = [n for n in names if low in n.lower()]
    if strict and hits:
        raise CrealityError(f"no file named exactly '{wanted}' on the printer", EXIT_USAGE,
                            hint="With --yes the full name is required. Did you mean: " + "; ".join(hits[:5]))
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise CrealityError(f"no file on the printer matches '{wanted}'", EXIT_USAGE, hint="See `creality files`.")
    raise CrealityError(f"'{wanted}' matches {len(hits)} files: " + "; ".join(hits[:10]), EXIT_USAGE,
                        hint="Use the full file name.")


MOTION_GCODE = re.compile(r"^(G0|G1|G2|G3|G28|G29|G30|G34|FORCE_MOVE|SET_KINEMATIC_POSITION|BED_MESH_CALIBRATE|"
                          r"PROBE.*|QUAD_GANTRY_LEVEL|Z_TILT_ADJUST|SCREWS_TILT_CALCULATE|ACCURATE_G28|ZDOWN.*|"
                          r"MANUAL_PROBE|Z_ENDSTOP_CALIBRATE|BOX_.*|LOAD_MATERIAL.*|QUIT_MATERIAL.*|NOZZLE_CLEAR.*)$")


def confirm_idle(host: str, cfg: dict, what: str, polls: int = 3, span: float = 15.0) -> dict:
    """For anything that moves the printer: the Creality websocket must answer and the printer must look idle on
    every one of several polls spread over `span` seconds (a single poll can look idle mid-preparation)."""
    t0, s = time.time(), None
    for i in range(polls):
        s = gather_status(host, cfg, use_ws=True, ws_wait=1.5)
        if s.get("printer_state_code") is None:
            raise CrealityError(f"refusing to {what}: the Creality websocket isn't answering, so 'idle' can't be "
                                "confirmed", EXIT_OFFLINE)
        if printer_busy(s):
            raise CrealityError(f"refusing to {what} while the printer is busy ({s['state']}"
                                f"{', ' + s['phase'] if s.get('phase') else ''})", EXIT_REFUSED,
                                hint="Motion is never sent to a busy printer; wait until it is idle.")
        if i < polls - 1:
            time.sleep(max(0.0, span / (polls - 1) - (time.time() - t0) / max(1, i + 1) * 0))
    return s


def is_creality_printer(host: str, cfg: dict) -> bool:
    """A printer known to speak Creality's websocket protocol: Moonraker fallbacks are never used on it."""
    if host in ("127.0.0.1", "localhost", "::1") and os.environ.get("CREALITY_ALLOW_MOONRAKER_FALLBACK"):
        return False  # tests of the generic-Klipper path only
    code = ((cfg.get("printers") or {}).get(host) or {}).get("model_code")
    return bool(code) or True  # every printer this CLI targets is a Creality K-series: assume yes


def power_loss_pending(snap: dict) -> bool:
    """True unless the printer clearly says there is no interrupted job to recover."""
    if not snap:
        return True
    return str(snap.get("repoPlrStatus", "0")).strip() not in ("0", "", "None")


def printer_busy(s: dict) -> bool:
    """A job is running, preparing, finishing a cancel, or the firmware is executing a sequence."""
    return (s["state"] in ACTIVE_STATES or bool(s.get("device_busy"))
            or s.get("klipper_idle_state") == "Printing" or s.get("printer_state_code") in (1, 5, 6, 7, 8))


def preflight(ctx: Ctx, s: dict, need_filament: bool = True) -> None:
    if s["klippy"] and s["klippy"] != "ready":
        raise CrealityError(f"printer firmware is not ready ({s['klippy']}: {s.get('message')})", EXIT_REFUSED,
                            hint="Fix the printer error on its screen, or `creality restart`.")
    if s["state"] in ACTIVE_STATES:
        raise CrealityError(f"printer is busy ({s['state']} {s.get('file')}, {s['progress']:.0f}%)", EXIT_REFUSED,
                            hint="Wait for it to finish, or `creality stop` first.")
    if s["state"] not in ("standby", "complete", "cancelled", "error"):
        raise CrealityError(f"printer is busy or not ready: state is '{s['state']}', not idle", EXIT_REFUSED,
                            hint="Wait until `creality status` shows Idle / Done.")
    if s.get("device_busy") or s.get("klipper_idle_state") == "Printing" or s.get("printer_state_code") in (6, 7, 8):
        raise CrealityError("printer is still busy (finishing the last job or running a sequence)", EXIT_REFUSED,
                            hint="Wait until `creality status` shows Idle for a minute, then try again.")
    if s.get("printer_state_code") is None and getattr(ctx.args, "_needs_ws", True):
        raise CrealityError("the Creality websocket (port 9999) isn't answering, so a start can't be verified", EXIT_OFFLINE,
                            hint="Check the printer, or start from its screen.")
    if need_filament and s.get("filament_detected") is False and not getattr(ctx.args, "force", False):
        raise CrealityError("no filament detected at the sensor", EXIT_REFUSED, hint="Load filament, or pass --force.")


def check_gcode_fits(ctx: Ctx, stats: dict, printer_model: str) -> list:
    problems = []
    pm = (stats.get("printer_model") or "").replace("Creality ", "").strip()
    if pm and printer_model and pm != printer_model:
        problems.append(f"sliced for a {pm}, but the printer is a {printer_model}")
    size = BED_SIZES.get(printer_model)
    bb = stats.get("bbox")
    if size and bb and len(bb) == 6:
        if bb[3] > size[0] + 1 or bb[4] > size[1] + 1 or bb[5] > size[2] + 0.5 or bb[0] < -1 or bb[1] < -1:
            problems.append(f"model reaches {bb[3]:.0f}×{bb[4]:.0f}×{bb[5]:.0f} mm, bed is {size[0]}×{size[1]}×{size[2]} mm")
    return problems


# --------------------------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------------------------

def cmd_logo(ctx: Ctx):
    if ctx.json:
        ctx.emit({"ok": True, "version": VERSION})
        return EXIT_OK
    print(logo(ctx.st))
    return EXIT_OK


def cmd_doctor(ctx: Ctx):
    st, checks = ctx.st, []

    def check(name, ok, detail="", critical=True):
        checks.append({"check": name, "ok": bool(ok), "detail": detail, "critical": critical})
        if not ctx.json:
            mark = st("✓", "green") if ok else (st("✗", "red") if critical else st("!", "yellow"))
            print(f" {mark} {name:<22} {st(detail, 'grey') if ok else detail}")

    if not ctx.json:
        print(logo(st) + "\n")
    cp = find_creality_print()
    check("Creality Print", cp, f"{cp['full_version']} · {cp['exe']}" if cp else f"not installed → {DOWNLOAD_URL}")
    if not cp:
        if ctx.json:
            ctx.emit({"ok": False, "checks": checks, "download": DOWNLOAD_URL})
        else:
            require_creality_print(st, interactive=True)
        return EXIT_NO_APP
    ctx._cp = cp
    sl = Slicer(cp)
    try:
        machines = sl.names("machine", "K2")
        check("Slicer profiles", machines, f"{len(sl.index('machine'))} printers, K2 family: {len(machines)} nozzle variants")
    except Exception as e:  # noqa: BLE001
        check("Slicer profiles", False, str(e))
    try:
        host = ctx.host()
    except CrealityError as e:
        check("Printer", False, f"{e} - {e.hint}")
        host = None
    if host:
        info = probe(host, 3.0)
        label = " ".join(x for x in (info.get("name"), info.get("model"), f"({info.get('model_code')})" if info.get("model_code") else "") if x)
        check("Printer reachable", info["online"], f"{host} {label}".strip())
        check("Moonraker API", info["moonraker"], f"port {MOONRAKER_PORT}, klippy {info.get('klippy', '?')}")
        check("Creality websocket", info["websocket"], f"port {WS_PORT}", critical=False)
        if info["online"]:
            remember_printer(ctx.cfg, info, make_default=not ctx.cfg.get("default"))
            save_config(ctx.cfg)
    if getattr(ctx.args, "slice_test", False):
        tmp = tempfile.mkdtemp(prefix="creality_doctor_")
        try:
            cube = os.path.join(tmp, "cube20.stl")
            write_cube_stl(cube, 20)
            r = sl.slice([cube], tmp, model=(ctx.cfg.get("printers", {}).get(host or "", {}).get("model") or "K2"))
            p = r["plates"][0]
            check("Test slice", True, f"20 mm cube → {fmt_dur(p['time_s'])}, {p['filament_g']} g in {r['seconds']}s")
        except CrealityError as e:
            check("Test slice", False, str(e).splitlines()[0])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    bad = [c for c in checks if not c["ok"] and c["critical"]]
    if ctx.json:
        ctx.emit({"ok": not bad, "checks": checks})
    else:
        print()
        print(st(" All good.", "green", "bold") if not bad else st(f" {len(bad)} problem(s) above.", "red", "bold"))
    return EXIT_OK if not bad else (EXIT_OFFLINE if any("Printer" in c["check"] for c in bad) else EXIT_ERR)


def write_cube_stl(path: str, size: float) -> None:
    s = size
    v = [(0, 0, 0), (s, 0, 0), (s, s, 0), (0, s, 0), (0, 0, s), (s, 0, s), (s, s, s), (0, s, s)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
             (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    write_stl(path, [(v[a], v[b], v[c]) for a, b, c in faces], b"creality-cli test cube")


def cmd_detect(ctx: Ctx):
    st, cp = ctx.st, ctx.cp
    if not ctx.json:
        print(logo(st) + "\n")
        ctx.say(st(" Creality Print ", "grey") + f"{cp['full_version']}  " + st(cp["exe"], "grey"))
    cands = known_printers(ctx.cfg, cp)
    found = []
    if cands and not ctx.args.scan:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for c, info in zip(cands, ex.map(lambda c: probe(c["host"], 3.0), cands)):
                merged = {**c, **{k: v for k, v in info.items() if v not in (None, "")}}
                found.append(merged)
    if ctx.args.scan or not any(f["online"] for f in found):
        if not ctx.json:
            ctx.say(st(" Scanning the local network for Creality printers…", "grey"))
        cb = None if ctx.json or not sys.stdout.isatty() else \
            (lambda d, t: (sys.stdout.write(f"\r {bar(st, 100 * d / t, 24)} {d}/{t} addresses"), sys.stdout.flush()))
        scanned = lan_scan(cb)
        if cb:
            sys.stdout.write("\r" + " " * 60 + "\r")
        hosts = {f["host"] for f in found}
        for s in scanned:
            if s["host"] in hosts:
                for f in found:
                    if f["host"] == s["host"]:
                        f.update({k: v for k, v in s.items() if v not in (None, "")})
            else:
                found.append(s)
    online = [f for f in found if f.get("online")]
    if online:
        remember_printer(ctx.cfg, online[0], make_default=not ctx.cfg.get("default") or ctx.cfg["default"] not in {o["host"] for o in online})
        for o in online[1:]:
            remember_printer(ctx.cfg, o, make_default=False)
        save_config(ctx.cfg)
    if ctx.json:
        ctx.emit({"ok": bool(online), "printers": found, "default": ctx.cfg.get("default"), "creality_print": cp})
        return EXIT_OK if online else EXIT_OFFLINE
    if not found:
        ctx.say(st(" ✗ No printer found.", "red") + " Is it switched on and on the same Wi-Fi/LAN as this PC?")
        return EXIT_OFFLINE
    print()
    for f in found:
        mark = st("●", "green") if f.get("online") else st("○", "red")
        name = f.get("name") or f.get("hostname") or "?"
        model = f.get("model") or model_name(f.get("model_code")) or "?"
        default = st("  (default)", "cyan") if f["host"] == ctx.cfg.get("default") else ""
        state = (st("online", "green") + st(f" · klippy {f.get('klippy')}", "grey")) if f.get("online") else st("offline", "red")
        print(f" {mark} {st(name, 'bold')}  {model} {st('(' + f['model_code'] + ')', 'grey') if f.get('model_code') else ''}"
              f"  {f['host']}  {state}{default}  {st('via ' + f.get('source', 'config'), 'grey')}")
    return EXIT_OK if online else EXIT_OFFLINE


def cmd_status(ctx: Ctx):
    host = ctx.host()
    s = gather_status(host, ctx.cfg, use_ws=not ctx.args.fast)
    s["busy"] = printer_busy(s)
    s["start_locked"] = bool(start_lock_reason(host))
    if ctx.json:
        ctx.emit({"ok": True, **s})
    elif ctx.args.line:
        print(status_line(ctx.st, s))
    else:
        print(render_status(ctx.st, s))
    return EXIT_OK


# --------------------------------------------------------------------------------------------
# Speed modes (Creality Print: Still / Stabil 50% / Standard 100% / Ultraschnell 125%)
#   silent  -> {"speedMode": 1}                      (the app shows it as 25 %)
#   others  -> {"speedMode": 0} then {"setFeedratePct": N}
# The K2 runs its start calibration at standard speed, so a requested mode is cached and a small
# background "speed guard" applies it once the real print has started (first layer), then exits.
# --------------------------------------------------------------------------------------------

SPEED_ALIASES = {
    "silent": "silent", "still": "silent", "quiet": "silent", "leise": "silent",
    "stable": "stable", "stabil": "stable", "slow": "stable", "langsam": "stable", "balanced": "stable",
    "standard": "standard", "normal": "standard", "default": "standard",
    "ultra": "ultra", "ultrafast": "ultra", "ultra-fast": "ultra", "ultraschnell": "ultra", "fast": "ultra",
    "sport": "ultra", "turbo": "ultra",
}
SPEED_PCT = {"silent": 25, "stable": 50, "standard": 100, "ultra": 125}
SPEED_LABELS = {"silent": "Silent (Still)", "stable": "Stable 50% (Stabil)", "standard": "Standard 100%",
                "ultra": "Ultra-fast 125% (Ultraschnell)"}
SPEED_FILE = os.path.join(CONFIG_DIR, "speed_pending.json")


def parse_speed(text) -> dict:
    """'silent' / 'still' / 'stabil' / 'standard' / 'ultra' / '50' / '125%' -> {name, pct, silent}."""
    t = str(text).strip().lower().rstrip("%")
    if t in SPEED_ALIASES:
        name = SPEED_ALIASES[t]
        return {"name": name, "pct": SPEED_PCT[name], "silent": name == "silent"}
    try:
        pct = float(t)
    except ValueError:
        raise CrealityError(f"unknown speed '{text}': use silent, stable (50), standard (100), ultra (125) "
                            "or a percentage 10-300", EXIT_USAGE)
    if not 10 <= pct <= 300:
        raise CrealityError("speed must be 10-300 %", EXIT_USAGE)
    pct = int(round(pct))
    name = {50: "stable", 100: "standard", 125: "ultra"}.get(pct, f"{pct}%")
    return {"name": name, "pct": pct, "silent": False}


def read_speed(snap: dict) -> dict | None:
    if not snap or ("speedMode" not in snap and "curFeedratePct" not in snap):
        return None
    if str(snap.get("speedMode")) == "1":
        return {"name": "silent", "pct": 25, "silent": True, "label": SPEED_LABELS["silent"]}
    pct = int(_f(snap.get("curFeedratePct"), 100) or 100)
    name = {50: "stable", 100: "standard", 125: "ultra"}.get(pct, f"{pct}%")
    return {"name": name, "pct": pct, "silent": False, "label": SPEED_LABELS.get(name, f"{pct}%")}


def speed_matches(cur: dict | None, want: dict) -> bool:
    if not cur:
        return False
    return cur["silent"] if want["silent"] else (not cur["silent"] and abs(cur["pct"] - want["pct"]) <= 1)


def apply_speed(host: str, want: dict) -> str:
    """Set the speed like Creality Print does. Returns the route used."""
    try:
        with CrealityWS(host) as ws:
            if want["silent"]:
                ws.set({"speedMode": 1})
            else:
                ws.set({"speedMode": 0}, settle=0.4)
                ws.set({"setFeedratePct": want["pct"]})
        return "ws"
    except (CrealityError, OSError, ConnectionError):
        if want["silent"]:
            raise CrealityError("silent mode needs the Creality websocket (port 9999), which isn't answering", EXIT_OFFLINE)
        Moonraker(host).gcode(f"M220 S{want['pct']}")
        return "moonraker"


def _load_pending() -> dict:
    try:
        with open(SPEED_FILE, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_pending(d: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = SPEED_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, SPEED_FILE)


def pending_speed_for(host: str, file: str) -> dict | None:
    d = _load_pending()
    if d and d.get("host") == host and (not file or d.get("file") == file) and time.time() - d.get("at", 0) < 86400:
        return d
    return None


def in_print_phase(s: dict) -> bool:
    """True once the start calibration (homing, levelling, flow test) is over and real layers are printing."""
    if s["state"] != "printing":
        return False
    if s.get("layer") and int(s["layer"]) >= 1:
        return True
    return (s.get("progress") or 0) >= 1.0


def spawn_speed_guard(host: str, file: str, want: dict) -> bool:
    _save_pending({"host": host, "file": file, "name": want["name"], "pct": want["pct"], "silent": want["silent"],
                   "status": "waiting", "at": time.time()})
    cmd = [sys.executable, os.path.abspath(__file__), "speed-guard", "--printer", host]
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # detached, own group, no window
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kw)
        return True
    except OSError:
        return False


def cmd_speed_guard(ctx: Ctx):
    """Hidden: wait for the print to leave calibration, then make sure the cached speed is set. One shot."""
    host = getattr(ctx.args, "printer", None) or ctx.host()
    log_path = os.path.join(CONFIG_DIR, "speed_guard.log")

    def log(msg):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")

    pend = pending_speed_for(host, "")
    if not pend:
        return EXIT_OK
    want, file = {"name": pend["name"], "pct": pend["pct"], "silent": pend["silent"]}, pend.get("file", "")
    log(f"guard started: {file} -> {want['name']}")
    deadline, attempts, confirmed, offline_since = time.time() + ctx.args.max_wait, 0, 0, None
    interval = ctx.args.interval
    ender = EndDetector(idle_polls=3, idle_seconds=min(20.0, interval * 3))
    while time.time() < deadline:
        cur_pend = _load_pending()
        if cur_pend.get("at") != pend.get("at"):
            log("a newer speed request replaced this one")
            return EXIT_OK
        try:
            s = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.2)
            offline_since = None
        except CrealityError as e:
            offline_since = offline_since or time.time()
            if time.time() - offline_since > float(os.environ.get("CREALITY_GUARD_OFFLINE_S") or 180):
                pend["status"] = "printer_offline"
                _save_pending(pend)
                log(f"printer gone for {time.time() - offline_since:.0f} s, giving up: {e}")
                return EXIT_OFFLINE
            time.sleep(interval)
            continue
        ended = ender.update(s, s.get("printer_state_code") is not None)
        if ended or (s["state"] in ACTIVE_STATES and file and s.get("file") and s["file"] != file):
            pend["status"] = "ended"
            _save_pending(pend)
            log(f"print ended ({s['state']}) before the speed could be confirmed")
            return EXIT_OK
        if in_print_phase(s):
            if speed_matches(s.get("speed"), want):
                confirmed += 1
                if confirmed >= 2:
                    pend["status"] = "applied"
                    _save_pending(pend)
                    log(f"speed is {want['name']}, done")
                    return EXIT_OK
            else:
                confirmed = 0
                cur = s.get("speed") or {}
                if attempts >= 1 and cur and cur.get("name") != "standard":
                    # not the calibration reset: someone picked another speed on the screen/app; respect it
                    pend["status"] = "overridden"
                    _save_pending(pend)
                    log(f"speed changed by hand to {cur.get('name')}, leaving it")
                    return EXIT_OK
                attempts += 1
                if attempts > 6:
                    pend["status"] = "failed"
                    _save_pending(pend)
                    log(f"gave up: printer stays at {s.get('speed')}")
                    return EXIT_ERR
                try:
                    via = apply_speed(host, want)
                    log(f"calibration over (layer {s.get('layer')}), speed was {(s.get('speed') or {}).get('name')}: "
                        f"set {want['name']} via {via}")
                except CrealityError as e:
                    log(f"could not set speed: {e}")
        time.sleep(interval)
    pend["status"] = "timeout"
    _save_pending(pend)
    log("timed out waiting for the print to start")
    return EXIT_ERR


def notify(title: str, body: str) -> bool:
    """Desktop notification (Windows toast / macOS / Linux notify-send) plus a terminal bell. Never raises."""
    log = os.environ.get("CREALITY_NOTIFY_LOG")
    if log:  # tests and headless setups: write instead of popping a toast
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"{title}\t{body}\n")
        return True
    try:
        if sys.stdout.isatty():
            sys.stdout.write("\a")
            sys.stdout.flush()
        if os.name == "nt":
            esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "''")
            ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                  "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
                  "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
                  f"$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{esc(title)}</text><text>{esc(body)}</text></binding></visual></toast>');"
                  "$t = [Windows.UI.Notifications.ToastNotification]::new($x);"
                  "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
                  "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($t)")
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                               timeout=20, creationflags=0x08000000)
            return r.returncode == 0
        if sys.platform == "darwin":
            q = lambda t: t.replace("\\", "\\\\").replace('"', '\\"')
            return subprocess.run(["osascript", "-e", f'display notification "{q(body)}" with title "{q(title)}"'],
                                  capture_output=True, timeout=10).returncode == 0
        if shutil.which("notify-send"):
            return subprocess.run(["notify-send", title, body], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        pass
    return False


class EndDetector:
    """Decides when a print has really ended.

    The K2 runs a long preparation (self-check, z-align, levelling, heating) during which Klipper says "standby"
    and the websocket can drop a poll, so one idle-looking poll proves nothing. An end needs the printer to say
    complete/cancelled/error twice, or to look idle for 3 polls over at least 20 s, with the websocket answering."""

    def __init__(self, idle_polls: int = 3, idle_seconds: float = 20.0):
        self.seen_active = False
        self.idle_n, self.idle_since, self.idle_with_ws = 0, None, False
        self.terminal_n = 0
        self.idle_polls, self.idle_seconds = idle_polls, idle_seconds
        self.last_active: dict | None = None

    def update(self, s: dict, had_ws: bool) -> bool:
        """Feed one poll. Returns True once the end is confirmed."""
        if s["state"] in ACTIVE_STATES:
            self.seen_active, self.last_active = True, s
            self.idle_n, self.idle_since, self.idle_with_ws, self.terminal_n = 0, None, False, 0
            return False
        if not self.seen_active:
            return False
        now = time.time()
        self.idle_n += 1
        self.idle_since = self.idle_since or now
        self.idle_with_ws = self.idle_with_ws or had_ws
        if s["state"] in ("complete", "cancelled", "error"):
            self.terminal_n += 1
            if self.terminal_n >= 2:
                return True
        return self.idle_n >= self.idle_polls and now - self.idle_since >= self.idle_seconds and self.idle_with_ws

    @property
    def unconfirmed(self) -> bool:
        return self.seen_active and self.idle_n > 0


def job_verdict(host: str, file: str) -> str | None:
    """'completed' / 'cancelled' / 'error' / ... for the newest history entry of this file, if Moonraker has one."""
    try:
        res = Moonraker(host, timeout=6).get("/server/history/list", {"limit": 5, "order": "desc"}) or {}
    except CrealityError:
        return None
    for j in res.get("jobs", []):
        if file and os.path.basename(j.get("filename") or "") == os.path.basename(file):
            return j.get("status")
    return None


def cmd_watch(ctx: Ctx):
    host, a = ctx.host(), ctx.args
    tty = sys.stdout.isatty() and not ctx.json
    t0, last_print, last_key = time.time(), 0.0, None
    anchor = None  # (seconds left according to the printer, when we read it)
    ender = EndDetector()
    s, shown, fails, paused_n, notified_pause = None, None, 0, 0, False
    try:
        while True:
            try:
                s = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.0)
                fails = 0
            except CrealityError as e:
                fails += 1
                if a.once or fails >= max(3, int(60 / max(1, a.interval))):
                    raise
                if not ctx.json:
                    msg = ctx.st(f"(printer not answering: {e}; retrying)", "yellow")
                    sys.stdout.write(("\r\x1b[2K" if tty else "") + msg + ("" if tty else "\n"))
                    sys.stdout.flush()
                time.sleep(a.interval)
                continue
            had_ws = s.get("printer_state_code") is not None
            # time left: the printer's own figure when we have it, counted down between reads
            now = time.time()
            if s.get("remaining_src") == "printer":
                anchor = (s["remaining_s"], now)
            elif s["state"] in ACTIVE_STATES and anchor:
                if s["state"] == "paused":
                    anchor = (anchor[0], now)  # the clock stops while paused
                s["remaining_s"] = int(max(0, anchor[0] - (now - anchor[1])))
                s["remaining_src"] = "printer"
            if s["remaining_s"] is not None and s["state"] in ACTIVE_STATES:
                s["eta"] = (dt.datetime.now() + dt.timedelta(seconds=s["remaining_s"])).strftime("%H:%M")
            ended = ender.update(s, had_ws)
            active = s["state"] in ACTIVE_STATES
            # while an end isn't confirmed, keep showing the last active line instead of a flickering "Idle"
            shown = s if (active or ended or not ender.unconfirmed or ender.last_active is None) else ender.last_active
            fname = shown.get("file") or "print"
            pname = shown["printer"].get("name") or host
            paused_n = paused_n + 1 if s["state"] == "paused" else 0
            if getattr(a, "notify", False):
                if paused_n == 2 and not notified_pause:
                    notified_pause = True
                    notify("Print paused", f"{fname} paused at {s['progress']:.0f}% on {pname} (filament runout?).")
                if s["state"] == "printing":
                    notified_pause = False
            key = (shown["state"], int(shown["progress"]), shown.get("layer"), shown.get("phase"))
            quiet = a.until_done and not ender.seen_active and not active and time.time() - t0 < 60
            if quiet:
                pass  # a job that was just sent may still look idle for a poll or two
            elif ctx.json:
                if key != last_key or time.time() - last_print >= a.heartbeat:
                    word = STATE_WORDS.get("preparing" if shown.get("phase") == "preparing" else shown["state"], (shown["state"],))[0]
                    print(json.dumps({"state": shown["state"], "phase": shown.get("phase"), "progress": shown["progress"],
                                      "layer": shown.get("layer"), "layers": shown.get("layers"),
                                      "remaining_s": shown.get("remaining_s"), "eta": shown.get("eta"),
                                      "file": shown.get("file"), "line": f"{word} [{shown['progress']:.0f}% Done]",
                                      "time": s["time"]}), flush=True)
                    last_print, last_key = time.time(), key
            elif tty:
                sys.stdout.write("\r\x1b[2K " + fit_width(status_line(ctx.st, shown, 16 if term_width() < 100 else 20), term_width() - 2))
                sys.stdout.flush()
                last_key = key
            elif key != last_key or time.time() - last_print >= a.heartbeat:
                print(status_line(ctx.st, shown), flush=True)
                last_print, last_key = time.time(), key
            if a.once:
                break
            if a.until_done:
                if not ender.seen_active:
                    if time.time() - t0 < getattr(a, "_wait_for_start_s", 60):  # a job just sent may take a moment
                        time.sleep(a.interval)
                        continue
                    if not ctx.json:
                        print(("\n" if tty else "") + ctx.st.t("Nothing is printing right now."))
                    return EXIT_OK
                if ended:
                    break
            if a.timeout and time.time() - t0 >= a.timeout:
                if tty:
                    print()
                return EXIT_STILL_RUNNING if (a.until_done and ender.seen_active and not ended) else EXIT_OK
            time.sleep(a.interval if not ender.unconfirmed else min(a.interval, 7.0))
    except KeyboardInterrupt:
        if tty:
            print()
        return 130
    if tty:
        print()
    if a.until_done and s:
        file = (ender.last_active or s).get("file") or s.get("file") or ""
        verdict = s["state"]
        if verdict not in ("complete", "cancelled", "error"):
            hist = job_verdict(host, file)
            verdict = {"completed": "complete", "cancelled": "cancelled", "error": "error",
                       "klippy_shutdown": "error", "klippy_disconnect": "error"}.get(hist or "", "ended")
        pname = s["printer"].get("name") or host
        if ctx.json:
            print(json.dumps({"state": verdict, "final": True, "file": file, "time": s["time"]}), flush=True)
        if verdict == "complete":
            if getattr(a, "notify", False):
                notify("Print finished ✓", f"{file or 'The print'} is done on {pname}.")
            ctx.say(ctx.st("✓ Print finished: ", "green", "bold") + file)
            return EXIT_OK
        if getattr(a, "notify", False):
            notify("Print stopped" if verdict != "error" else "Printer error",
                   f"{file or 'The print'} ended ({verdict}) on {pname}.")
        ctx.say(ctx.st(f"Print ended: {verdict}", "yellow", "bold") + f" {file} {s.get('message') or ''}")
        return EXIT_JOB_FAILED
    return EXIT_OK


def _slice_kwargs(ctx: Ctx, printer_model: str | None) -> dict:
    a = ctx.args
    overrides = {}
    if a.infill is not None:
        overrides["sparse_infill_density"] = f"{a.infill:g}%"
    if a.supports:
        overrides["enable_support"] = "1"
        overrides["support_type"] = "tree(auto)" if a.supports == "tree" else "normal(auto)"
    if a.brim is not None:
        overrides["brim_type"] = "no_brim" if a.brim <= 0 else "outer_only"
        if a.brim > 0:
            overrides["brim_width"] = f"{a.brim:g}"
    if a.walls is not None:
        overrides["wall_loops"] = str(a.walls)
    if a.nozzle_temp is not None:
        overrides["nozzle_temperature"] = str(a.nozzle_temp)
        overrides["nozzle_temperature_initial_layer"] = str(a.nozzle_temp)
    if a.bed_temp is not None:
        for k in ("hot_plate_temp", "hot_plate_temp_initial_layer", "textured_plate_temp", "textured_plate_temp_initial_layer",
                  "cool_plate_temp", "cool_plate_temp_initial_layer", "eng_plate_temp", "eng_plate_temp_initial_layer"):
            overrides[k] = str(a.bed_temp)
    for kv in a.set or []:
        if "=" not in kv:
            raise CrealityError(f"--set needs key=value, got '{kv}'", EXIT_USAGE)
        k, v = kv.split("=", 1)
        overrides[k.strip()] = v.strip()
    if a.copies < 1 or a.copies > 200:
        raise CrealityError("--copies must be 1-200", EXIT_USAGE)
    if not 1 <= a.scale <= 2000:
        raise CrealityError("--scale must be 1-2000 %", EXIT_USAGE)
    model = a.model or printer_model or ctx.cfg.get("model") or "K2"
    return dict(model=model, nozzle=a.nozzle, layer=a.layer, filament=a.filament or ctx.cfg.get("filament"),
                process=a.process, overrides=overrides, keep_project_settings=a.project_settings,
                thumbnails=not a.no_thumbnail, color=a.color or ctx.cfg.get("color") or "#000000",
                copies=a.copies, scale=a.scale)


def _printer_model(ctx: Ctx, host: str | None) -> str | None:
    if not host:
        return None
    p = (ctx.cfg.get("printers") or {}).get(host, {})
    return p.get("model") or None


def _do_slice(ctx: Ctx, models: list, out_dir: str | None, printer_model: str | None) -> dict:
    kw = _slice_kwargs(ctx, printer_model)
    out_dir = out_dir or os.path.dirname(os.path.abspath(models[0]))
    if not ctx.json:
        ctx.say(ctx.st("Slicing ", "cyan", "bold") + ", ".join(os.path.basename(m) for m in models)
                + ctx.st(f"  for the {kw['model']} · {kw['nozzle']} mm nozzle"
                         + (f" · {kw['layer']} mm layers" if kw["layer"] else "")
                         + (f" · {kw['filament']}" if kw["filament"] else ""), "grey"))
    r = Slicer(ctx.cp).slice(models, out_dir, **kw)
    if getattr(ctx.args, "preview", None):
        for p in r["plates"]:
            th = gcode_thumbnails(p["path"])
            if th:
                big = th[max(th, key=lambda k: k[0] * k[1])]
                dest = os.path.splitext(p["path"])[0] + ".png" if ctx.args.preview == "auto" or len(r["plates"]) > 1 \
                    else ctx.args.preview
                with open(dest, "wb") as f:
                    f.write(big)
                p["preview"] = os.path.abspath(dest)
    if not ctx.json:
        for p in r["plates"]:
            ctx.ok(f"{p['name']}  " + ctx.st(f"{fmt_dur(p['time_s'])} · {p.get('filament_g') or '?'} g · "
                                             f"{p.get('filament_m') or '?'} m · {p.get('layers') or '?'} layers", "bold"))
            ctx.say(ctx.st(f"   {p['path']}", "grey"))
            if p.get("preview"):
                ctx.say(ctx.st(f"   preview {p['preview']}", "grey"))
        for note in r.get("notes") or []:
            ctx.warn(note)
        ctx.say(ctx.st(f"   profiles: {r['process']} | {r['filament']}" +
                       (f" | overrides {r['overrides']}" if r["overrides"] else "") + f" | {r['seconds']}s", "grey"))
    supports_on = (kw.get("overrides") or {}).get("enable_support") == "1"
    if not supports_on and not getattr(ctx.args, "no_support_check", False):
        try:
            got = support_check(models, getattr(ctx.args, "support_angle", 30.0) or 30.0)
        except Exception:  # noqa: BLE001 - the hint must never break a slice
            got = None
        if got:
            res, tris = got
            r["support_suggestion"] = _supports_mod().public(res)
            for p in r["plates"]:
                p["support_suggestion"] = {"needs_supports": res["needs_supports"], "summary": res["summary"]}
            if res["needs_supports"] and not ctx.json:
                for ln in _support_lines(ctx.st, res, os.path.basename(models[0])):
                    ctx.say(ln)
                if sys.stdin.isatty() and sys.stdout.isatty() and not getattr(ctx.args, "yes", False):
                    while True:
                        try:
                            ans = input(ctx.st("    [a] add supports and re-slice  [v] view the areas  [Enter] keep as is: ",
                                               "yellow")).strip().lower()
                        except EOFError:
                            ans = ""
                        if ans == "v":
                            dest = os.path.join(out_dir, os.path.splitext(os.path.basename(models[0]))[0] + "_supports.png")
                            try:
                                with open(dest, "wb") as f:
                                    f.write(_supports_mod().render(tris, res))
                                ctx.say(ctx.st(f"    saved {dest}", "grey"))
                                if os.name == "nt":
                                    os.startfile(dest)  # type: ignore[attr-defined]
                            except ImportError:
                                ctx.warn("the preview needs Pillow (pip install pillow)")
                            continue
                        if ans == "a":
                            ctx.args.supports = ctx.args.supports or "tree"
                            ctx.args.no_support_check = True
                            return _do_slice(ctx, models, out_dir, printer_model)
                        break
    return r


def _supports_mod():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import supports  # separate module: mesh analysis for the support suggestion
    return supports


def support_check(models: list, angle: float = 30.0) -> dict | None:
    """Analyse the model(s) for areas that would print in mid-air. None if the format can't be read."""
    S = _supports_mod()
    tris = []
    for m in models:
        tris += read_mesh(m, max_tris=10 ** 9)
    if not tris:
        return None
    return S.analyze(tris, threshold_deg=angle), tris


def _support_lines(st: Style, res: dict, model_hint: str) -> list:
    lines = [st("[!] ", "yellow", "bold") + st(res["summary"], "yellow")]
    for r in [r for r in res["regions"] if r["kind"] == "overhang"][:6]:
        c = r["center"]
        lines.append(st(f"    #{r['id']} ", "yellow") + f"{r['area_mm2']:.0f} mm² at x={c[0]:.0f} y={c[1]:.0f} z={c[2]:.0f}"
                     + st(f"  ({r['flattest_deg']:.0f}° from flat, lowest point {r['height_above_bed']:.0f} mm above the bed, "
                          f"{r['anchored_pct']}% of its edge on a wall)", "grey"))
    if res["floating"]:
        p = res["floating"][0]
        lines.append(st("    mid-air start ", "yellow") + f"at x={p[0]:.0f} y={p[1]:.0f} z={p[2]:.0f}"
                     + (st(f" (+{len(res['floating']) - 1} more)", "grey") if len(res["floating"]) > 1 else ""))
    lines.append(st(f"    add them with --supports, or look first: creality supports {model_hint} --preview", "grey"))
    return lines


def cmd_supports(ctx: Ctx):
    """Where would this model print in mid-air? Lists the areas with positions, optionally renders them."""
    a = ctx.args
    for m in a.models:
        if not os.path.isfile(m):
            raise CrealityError(f"model file not found: {m}", EXIT_USAGE)
    got = support_check(a.models, a.angle)
    if not got:
        raise CrealityError("can't read this format for the support check (use STL, OBJ or 3MF)", EXIT_USAGE)
    res, tris = got
    S = _supports_mod()
    out = S.public(res)
    if a.preview:
        dest = a.preview if a.preview != "auto" else os.path.splitext(os.path.abspath(a.models[0]))[0] + "_supports.png"
        try:
            with open(dest, "wb") as f:
                f.write(S.render(tris, res))
            out["preview"] = os.path.abspath(dest)
        except ImportError:
            out["preview_error"] = "the preview needs Pillow (pip install pillow)"
    if ctx.json:
        ctx.emit({"ok": True, **out})
        return EXIT_OK
    if res["needs_supports"]:
        for ln in _support_lines(ctx.st, res, os.path.basename(a.models[0]))[:-1]:
            ctx.say(ln)
    else:
        ctx.ok(res["summary"])
    bridges = [r for r in res["regions"] if r["kind"] == "bridge"]
    if bridges and not ctx.args.quiet:
        ctx.say(ctx.st("    bridges: " + ", ".join(f"#{r['id']} {r['area_mm2']:.0f} mm² at z={r['center'][2]:.0f}"
                                                    for r in bridges[:6]), "grey"))
    if out.get("preview"):
        ctx.say(ctx.st(f"    preview (orange = needs support, yellow = bridge, red = mid-air start): {out['preview']}", "grey"))
        if a.open and os.name == "nt":
            os.startfile(out["preview"])  # type: ignore[attr-defined]
    elif out.get("preview_error"):
        ctx.warn(out["preview_error"])
    return EXIT_OK


def cmd_slice(ctx: Ctx):
    host = None
    try:
        host = resolve_host(ctx.args, ctx.cfg, ctx.cp)
    except CrealityError:
        pass
    r = _do_slice(ctx, ctx.args.models, ctx.args.out, _printer_model(ctx, host))
    if ctx.json:
        ctx.emit(r)
    return EXIT_OK


def printer_file_name(name: str) -> str:
    """Creality Print strips these characters before uploading; the printer's start path relies on it."""
    clean = re.sub(r'[\\/:*?"\'<>|]', "", os.path.basename(name)).strip()
    return clean or "print.gcode"


def _upload(ctx: Ctx, mr: Moonraker, path: str, remote: str | None) -> str:
    remote = printer_file_name(remote or os.path.basename(path))
    if not remote.lower().endswith(".gcode"):
        remote += ".gcode"
    existing = {f["path"] for f in mr.files()}
    if remote in existing and not ctx.args.overwrite:
        stem, i = remote[:-6], 2
        while f"{stem}_{i}.gcode" in existing:
            i += 1
        remote = f"{stem}_{i}.gcode"
    res = mr.upload(path, remote, progress=ctx.progress("Uploading"))
    stored = ((res or {}).get("item") or {}).get("path") or remote
    if not ctx.json:
        ctx.ok(f"Uploaded to the printer as {ctx.st(stored, 'bold')}")
    return stored


def _start(ctx: Ctx, mr: Moonraker, remote: str, host: str) -> str:
    """Start a printer-side file the way Creality Print does (websocket opGcodeFile). There is NO other route:
    a Moonraker /printer/print/start skips the K2's own homing/levelling (2026-12-10 nozzle crash)."""
    if (getattr(ctx.args, "via", "auto") or "auto") == "moonraker":
        raise CrealityError("starting through Moonraker is disabled: it skips the printer's own homing/levelling "
                            "sequence and can crash the bed into the nozzle", EXIT_REFUSED,
                            hint="Start through the Creality websocket (the default), or from the printer screen.")
    root = mr.gcode_root().rstrip("/")
    try:
        with CrealityWS(host) as ws:
            ws.set({"opGcodeFile": f"printprt:{root}/{remote}", "enableSelfTest": 0}, settle=1.5)
    except (CrealityError, OSError, ConnectionError) as e:
        raise CrealityError(f"the start could not be sent over the Creality websocket ({e}); nothing else was tried",
                            EXIT_OFFLINE, hint="Check `creality status` before trying again; the printer may still "
                                               "have received it.")
    return "ws"


START_STAMP = os.path.join(CONFIG_DIR, "last_start.json")
START_COOLDOWN_S = 360.0  # the K2's preparation alone takes ~4 min


def _cooldown_s(host: str) -> float:
    if host in ("127.0.0.1", "localhost") and os.environ.get("CREALITY_START_COOLDOWN"):
        return float(os.environ["CREALITY_START_COOLDOWN"])  # tests against the fake printer only
    return START_COOLDOWN_S


def check_start_cooldown(host: str, s: dict) -> None:
    """Block a second start while an earlier one may still be taking over. A job the printer itself reports as
    finished or stopped (and not busy) ends the cool-down early."""
    if s.get("printer_state_code") in (2, 4) and not s.get("device_busy") and s.get("klipper_idle_state") != "Printing" \
            and (_recent_start_age() or 0) >= 60 and host:
        for _ in range(3):  # one stale reading caused the incident: insist on a stable "done/stopped"
            time.sleep(7.0 if host not in ("127.0.0.1", "localhost") else 0.3)
            again = gather_status(host, load_config(), use_ws=True, ws_wait=1.0)
            if again.get("printer_state_code") not in (2, 4) or printer_busy(again):
                break
        else:
            return
    try:
        with open(START_STAMP, encoding="utf-8") as f:
            d = json.load(f)
        ago = time.time() - max([float(v) for v in d.values()] or [0])  # any start to any address of this printer
    except FileNotFoundError:
        return
    except (OSError, ValueError, TypeError, AttributeError):
        ago = 0.0  # unreadable stamp: assume a start just went out
    if ago < 0:
        ago = 0.0  # stamp from the future (clock change): assume recent
    if 0 <= ago < _cooldown_s(host):
        raise CrealityError(f"a print start was sent to this printer {ago:.0f} s ago", EXIT_REFUSED,
                            hint="The K2 may still be taking over the job (its preparation takes minutes). Check "
                                 "`creality status`; a new start is possible after 6 minutes.")


def _recent_start_age():
    try:
        with open(START_STAMP, encoding="utf-8") as f:
            d = json.load(f)
        return time.time() - max(float(v) for v in d.values())
    except (OSError, ValueError):
        return None


def stamp_start(host: str) -> None:
    try:
        with open(START_STAMP, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d[host] = time.time()
    os.makedirs(CONFIG_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="last_start.", suffix=".tmp", dir=CONFIG_DIR)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, START_STAMP)


def open_in_creality_print(cp: dict, path: str) -> None:
    """Hand a G-code file to the Creality Print app: it opens in the preview, the user presses Print / Send there."""
    log = os.environ.get("CREALITY_HANDOFF_LOG")
    if log:  # tests and headless setups: record instead of launching the app
        with open(log, "a", encoding="utf-8") as f:
            f.write(os.path.abspath(path) + "\n")
        return
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
          "close_fds": True, "cwd": cp["root"]}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # detached, own process group (it is a GUI app)
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen([cp["exe"], os.path.abspath(path)], **kw)
    except OSError as e:
        raise CrealityError(f"could not open Creality Print ({e})", EXIT_NO_APP)


def wait_for_start(host: str, cfg: dict, remote: str, seconds: float):
    """Poll until the printer reports the job (the K2's own state flips within a second or two). -> (status, started)"""
    end, after = time.time() + seconds, None
    while True:
        try:
            after = gather_status(host, cfg, use_ws=True, ws_wait=1.0)
            if after["state"] in ACTIVE_STATES and (not after.get("file") or after["file"] == remote):
                return after, True
        except CrealityError:
            pass
        if time.time() >= end:
            return after or {"state": "unknown", "file": ""}, False
        time.sleep(1.0)


def _resolve_input(ctx: Ctx, mr: Moonraker, host: str, target: str, printer_model: str):
    """Turn whatever the user gave (model, local gcode, remote name) into (kind, path_or_name, stats)."""
    ext = os.path.splitext(target)[1].lower()
    if os.path.isfile(target) and not getattr(ctx.args, "_from_start", False):
        if ext in (".gcode", ".gco", ".g"):
            return "local", target, gcode_stats(target)
        r = _do_slice(ctx, [target], ctx.args.out or os.path.join(CONFIG_DIR, "sliced"), printer_model)
        if len(r["plates"]) > 1:
            ctx.warn(f"the model sliced into {len(r['plates'])} plates; sending plate 1 only")
        p = r["plates"][0]
        return "local", p["path"], p
    if ext in (".stl", ".3mf", ".obj", ".step", ".stp") or os.sep in target or "/" in target:
        raise CrealityError(f"file not found: {target}", EXIT_USAGE)
    if getattr(ctx.args, "_from_start", False) is False and ext in (".gcode", ".gco", ".g"):
        pass  # `print name.gcode` without a local file: fall through to the printer's files
    remote = find_remote(mr, target, strict=getattr(ctx.args, "yes", False))
    return "remote", remote, remote_gcode_stats(mr, remote)


LOCK_FILE = os.path.join(CONFIG_DIR, "START_LOCKED.txt")
SKILL_LOCK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "START_LOCKED.txt")


def start_lock_reason(host: str | None = None) -> str | None:
    """The lock in the active config folder AND in the user's real ~/.creality: CREALITY_HOME can't dodge it. Only a
    test run against the local fake printer (127.0.0.1 with its own CREALITY_HOME) looks at its own folder alone.
    Anything but 'file not found' counts as locked."""
    paths = [LOCK_FILE]
    fake = (host in ("127.0.0.1", "localhost", "::1") and os.environ.get("CREALITY_HOME")
            and (ws_snapshot(host, 1.0).get("hostname") or "").startswith("Fake K2"))
    if not fake:
        paths.append(os.path.join(HOME, ".creality", "START_LOCKED.txt"))
        paths.append(SKILL_LOCK_FILE)  # next to creality.py: no environment variable can point this elsewhere
    for path in dict.fromkeys(paths):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip() or "locked"
        except FileNotFoundError:
            continue
        except OSError as e:
            return f"lock file unreadable ({e})"
    return None


def require_start_unlocked(host: str | None = None):
    why = start_lock_reason(host)
    if why:
        raise CrealityError("starting prints is LOCKED: " + why.splitlines()[0], EXIT_REFUSED,
                            hint="Only the printer's owner can lift this, at a terminal: `creality unlock-starts`. "
                                 "Agents: tell the user, don't try to work around it.")


def cmd_unlock_starts(ctx: Ctx):
    why = start_lock_reason()
    if not why:
        ctx.ok("Starting prints is not locked.")
        return EXIT_OK
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or ctx.json:
        raise CrealityError("unlock-starts must be run by a person at an interactive terminal", EXIT_REFUSED)
    print(ctx.st("Print starts were locked:", "red", "bold"))
    print(why)
    ans = input(ctx.st("Type UNLOCK to allow starting prints again: ", "yellow")).strip()
    if ans != "UNLOCK":
        raise CrealityError("not unlocked", EXIT_REFUSED)
    for path in dict.fromkeys((LOCK_FILE, os.path.join(HOME, ".creality", "START_LOCKED.txt"), SKILL_LOCK_FILE)):
        if os.path.exists(path):
            os.replace(path, path + ".lifted")
    ctx.ok("Direct print starts are allowed again.")
    return EXIT_OK


def cmd_print(ctx: Ctx):
    a, st = ctx.args, ctx.st
    direct = bool(getattr(a, "direct", False) or getattr(a, "_trial", False))
    handoff = not direct and not getattr(a, "dry_run", False)
    host = ctx.host()
    if direct and not getattr(a, "dry_run", False):
        require_start_unlocked(host)
    mr = Moonraker(host)
    s = gather_status(host, ctx.cfg)
    printer_model = s["printer"].get("model") or _printer_model(ctx, host) or "K2"
    busy_note = None
    if getattr(a, "dry_run", False) or handoff:
        try:  # planning the next job while one runs is fine: report it instead of refusing
            preflight(ctx, s)
        except CrealityError as e:
            busy_note = f"right now: {e}"
    else:
        preflight(ctx, s)
        check_start_cooldown(host, s)
    want_speed = parse_speed(a.speed) if getattr(a, "speed", None) else None
    kind, target, stats = _resolve_input(ctx, mr, host, a.target, printer_model)
    problems = check_gcode_fits(ctx, stats, printer_model)
    if problems and not a.force:
        raise CrealityError("refusing to send: " + "; ".join(problems), EXIT_REFUSED, hint="Re-slice for this printer, or pass --force.")
    for pr in problems:
        ctx.warn(pr)
    name = os.path.basename(target)
    est = f" (about {fmt_dur(stats.get('time_s'))}" + (f", {stats['filament_g']} g" if stats.get("filament_g") else "") + ")" \
        if stats.get("time_s") else ""
    pname = s["printer"].get("name") or host
    if getattr(a, "dry_run", False):
        plan = {"ok": True, "dry_run": True, "would_print": name, "source": kind, "path": target if kind == "local" else None,
                "printer": s["printer"], "estimate_s": stats.get("time_s"), "filament_g": stats.get("filament_g"),
                "layers": stats.get("layers"), "warnings": problems + ([busy_note] if busy_note else []),
                "filament_detected": s.get("filament_detected"),
                "preview": stats.get("preview"), "speed": want_speed,
                "support_suggestion": stats.get("support_suggestion")}
        if ctx.json:
            ctx.emit(plan)
        else:
            ctx.ok(f"Dry run: would print {ctx.st(name, 'bold')}{est} on {pname}. Nothing was sent.")
        return EXIT_OK
    if handoff:
        return _handoff(ctx, s, kind, target, stats, problems + ([busy_note] if busy_note else []), want_speed)
    sp_txt = f" at {SPEED_LABELS.get(want_speed['name'], want_speed['name'])}" if want_speed else ""
    if getattr(a, "_trial", False):
        ctx.confirm(f"TRIAL on {pname}: start {name}, then cancel it as soon as the printer has accepted the job "
                    "(during its self-check, before anything is printed). The printer will move. Continue?")
    else:
        ctx.confirm(f"Start printing {name}{est}{sp_txt} on {pname}? The bed must be clear.")
    remote = _upload(ctx, mr, target, a.name) if kind == "local" else target
    fresh = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.5)  # the state may have changed while slicing/asking
    preflight(ctx, fresh)
    if printer_busy(fresh):
        raise CrealityError("printer became busy before the start was sent; nothing was started", EXIT_REFUSED)
    check_start_cooldown(host, fresh)
    require_start_unlocked(host)
    stamp_start(host)  # before sending: even a failed/ambiguous start blocks an immediate second one
    via = _start(ctx, mr, remote, host)
    after, started = wait_for_start(host, ctx.cfg, remote, 30)
    # NEVER fall back to Moonraker's print/start on a Creality printer: it runs the file without the K2's own
    # pre-print sequence (homing / z-align / probing). On 2026-12-10 that path crashed the bed into the nozzle.
    if getattr(a, "_trial", False):
        return _finish_trial(ctx, host, mr, remote, after, started, via)
    guard = spawn_speed_guard(host, remote, want_speed) if (want_speed and started) else False
    if ctx.json:
        ctx.emit({"ok": started, "started": started, "file": remote, "via": via, "estimate_s": stats.get("time_s"),
                  **({} if started else {"warning": "start sent but not confirmed; do NOT send it again, check "
                                                     "`creality status` in a minute"}),
                  "state": after["state"], "speed": want_speed, "speed_guard": guard})
    else:
        if started:
            ctx.ok(st("Print started: ", "green", "bold") + remote)
        else:
            ctx.warn(f"start sent but not confirmed (printer says '{after['state']}'). Do NOT send it again: "
                     "check `creality status` in a minute.")
        if guard:
            ctx.say(st(f"   Speed: {SPEED_LABELS.get(want_speed['name'], want_speed['name'])} is cached; "
                       "it gets set as soon as the calibration is done.", "grey"))
        ctx.say(st("   Follow it with: ", "grey") + st("creality watch", "cyan"))
    if a.watch:
        for k, v in (("until_done", True), ("once", False), ("timeout", 0), ("interval", 5.0), ("heartbeat", 60.0)):
            setattr(ctx.args, k, v)
        ctx.args.notify = getattr(ctx.args, "notify", False)
        return cmd_watch(ctx) if started else EXIT_ERR
    return EXIT_OK if started else EXIT_ERR


def _handoff(ctx: Ctx, s: dict, kind: str, target: str, stats: dict, warnings: list, want_speed) -> int:
    """Open the prepared G-code in Creality Print; the user sends / starts it there (Creality's own path)."""
    a = ctx.args
    pname = s["printer"].get("name") or s["printer"].get("host")
    if kind == "remote":
        raise CrealityError(f"'{target}' is already on the printer: start it from the printer's screen (Files) or "
                            "from Creality Print's device page", EXIT_USAGE,
                            hint="The CLI doesn't start prints itself; that's Creality Print's job.")
    open_in_creality_print(ctx.cp, target)
    nxt = (f"In Creality Print: check the preview, press Print (or Send to only upload) and pick {pname}. "
           "Then follow it with `creality watch`.")
    if want_speed:
        nxt += f" Set the speed to {SPEED_LABELS.get(want_speed['name'], want_speed['name'])} there or with `creality speed` once printing."
    res = {"ok": True, "handoff": True, "opened_in": "Creality Print", "file": os.path.abspath(target),
           "estimate_s": stats.get("time_s"), "filament_g": stats.get("filament_g"), "layers": stats.get("layers"),
           "warnings": warnings, "support_suggestion": stats.get("support_suggestion"), "preview": stats.get("preview"),
           "next": nxt}
    if ctx.json:
        ctx.emit(res)
    else:
        ctx.ok(f"Opened {ctx.st(os.path.basename(target), 'bold')} in Creality Print.")
        for w in warnings:
            ctx.warn(w)
        ctx.say("   " + nxt)
    if getattr(a, "watch", False):
        for k, v in (("until_done", True), ("once", False), ("timeout", 0), ("interval", 5.0), ("heartbeat", 60.0)):
            setattr(a, k, v)
        a.notify = getattr(a, "notify", False)
        a._wait_for_start_s = 900  # give the user time to press Print
        return cmd_watch(ctx)
    return EXIT_OK


def _finish_trial(ctx: Ctx, host: str, mr: Moonraker, remote: str, after: dict, started: bool, via: str):
    """Trial run: the job was sent; cancel it before the first layer and report what the printer did."""
    a, t0 = ctx.args, time.time()
    phases, stopped_early = [after.get("phase") or after.get("state")], False
    if started:
        while time.time() - t0 < max(0.0, a.hold):
            s = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.0)
            phases.append(s.get("phase") or s["state"])
            if in_print_phase(s):
                stopped_early = True
                break
            time.sleep(1.0)
    final, stopped = after, False
    if not started:  # the printer may still take the job late: keep watching for it so the trial never leaves one running
        end = time.time() + 30
        while time.time() < end:
            time.sleep(1.5)
            final = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.0)
            if printer_busy(final):
                started = True
                break
    if True:  # always send the stop: harmless when nothing runs, essential when something does
        for attempt in range(3):  # websocket only (no Moonraker macros on top of the K2's own sequence)
            try:
                with CrealityWS(host) as ws:
                    ws.set({"stop": 1})
                break
            except (CrealityError, OSError, ConnectionError):
                time.sleep(2.0)
        end = time.time() + 90
        while time.time() < end:
            time.sleep(1.5)
            final = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.0)
            if not printer_busy(final):
                stopped = True
                break
    res = {"ok": started and stopped, "trial": True, "file": remote, "via": via, "accepted": started,
           "phases_seen": [p for i, p in enumerate(phases) if p and (i == 0 or p != phases[i - 1])],
           "reached_first_layer": stopped_early, "stopped": stopped, "final_state": final.get("state")}
    if ctx.json:
        ctx.emit(res)
    else:
        if started:
            ctx.ok(f"Printer accepted {remote} (via {via})" + (" and reached the first layer" if stopped_early else ""))
        else:
            ctx.warn(f"printer did not report the job within 20 s (state {after.get('state')})")
        (ctx.ok if stopped else ctx.warn)(f"{'Cancelled' if stopped else 'Cancel NOT confirmed'}: printer is {final.get('state')}")
    return EXIT_OK if res["ok"] else EXIT_ERR


def cmd_trial(ctx: Ctx):
    a = ctx.args
    a._trial, a.watch, a.dry_run, a.speed = True, False, False, None
    return cmd_print(ctx)


def cmd_send(ctx: Ctx):
    a = ctx.args
    if a.start or not a.direct:
        a.target, a.watch = a.file, getattr(a, "watch", False)
        return cmd_print(ctx)  # --start / default: Creality Print does the sending (handoff)
    host = ctx.host()
    require_start_unlocked(host)
    mr = Moonraker(host)
    s = gather_status(host, ctx.cfg, use_ws=True)
    if printer_busy(s):
        raise CrealityError("refusing a direct upload while the printer is busy", EXIT_REFUSED,
                            hint="Use the default (`send` opens the file in Creality Print), or wait until it is idle.")
    printer_model = s["printer"].get("model") or _printer_model(ctx, host) or "K2"
    kind, path, stats = _resolve_input(ctx, mr, host, a.file, printer_model)
    if kind == "remote":
        raise CrealityError(f"'{a.file}' is already on the printer", EXIT_USAGE)
    problems = check_gcode_fits(ctx, stats, printer_model)
    if problems and not a.force:
        raise CrealityError("refusing to send: " + "; ".join(problems), EXIT_REFUSED,
                            hint="Re-slice for this printer, or pass --force.")
    ctx.confirm(f"Upload {os.path.basename(path)} to the printer directly (not through Creality Print)?")
    for pr in problems:
        ctx.warn(pr)
    remote = _upload(ctx, mr, path, a.name)
    if ctx.json:
        ctx.emit({"ok": True, "file": remote, "warnings": problems, "estimate_s": stats.get("time_s")})
    else:
        ctx.say(ctx.st("   Start it with: ", "grey") + ctx.st(f'creality start "{remote}"', "cyan"))
    return EXIT_OK


def cmd_start(ctx: Ctx):
    a = ctx.args
    if not a.direct:
        raise CrealityError(f"start '{a.file}' from the printer's screen (Files) or Creality Print's device page",
                            EXIT_USAGE, hint="The CLI doesn't start prints itself; that's Creality Print's job. "
                                             "(`--direct` exists but is locked after the 2026-12-10 incident.)")
    a.target, a.out, a.name = a.file, None, None
    a._from_start = True  # `start` only ever means a file that is already on the printer
    return cmd_print(ctx)


def _simple_action(ctx: Ctx, path: str, verb: str, states_ok: tuple, confirm: str | None = None, ws_params=None):
    """pause / resume / cancel the running job: Creality's websocket first (what Creality Print sends), then Moonraker."""
    host = ctx.host()
    mr = Moonraker(host)
    s = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.2)
    if s["state"] not in states_ok:
        raise CrealityError(f"nothing to {verb}: printer is {s['state']}", EXIT_REFUSED)
    if confirm:
        ctx.confirm(confirm.format(file=s.get("file") or "the current print", pct=s["progress"]))
    want = {"pause": ("paused",), "resume": ("printing",), "cancel": ("cancelled", "standby", "complete", "error")}[verb]
    via = getattr(ctx.args, "via", "auto") or "auto"
    sent = None
    if ws_params and via in ("auto", "ws"):
        try:
            with CrealityWS(host) as ws:
                params = ws_params
                if verb == "resume" and power_loss_pending(ws.snapshot(wait=1.5)):
                    # resuming after a power loss restarts an interrupted job: treat it like a start
                    require_start_unlocked(host)
                    if not getattr(ctx.args, "yes", False) or not getattr(ctx.args, "confirm_power_loss", False):
                        raise CrealityError("this would resume a job interrupted by a power loss (the printer moves "
                                            "and heats)", EXIT_REFUSED,
                                            hint="Check the print and the bed first; then `creality resume "
                                                 "--power-loss --yes`, or resume from the printer screen.")
                    params = {"repoPlrStatus": 1}
                ws.set(params)
            sent = "ws"
        except CrealityError as e:
            if via == "ws" or e.code == EXIT_REFUSED:  # a refusal is an answer, not a connection problem
                raise
        except (OSError, ConnectionError):
            if via == "ws":
                raise
    if not sent:
        if is_creality_printer(host, ctx.cfg) or port_open(host, WS_PORT, 1.5) or ws_snapshot(host, 1.0):
            raise CrealityError(f"could not send {verb} over the Creality websocket; not falling back to Moonraker "
                                "(its macros would move the head on top of the printer's own sequence)", EXIT_OFFLINE,
                                hint="Use the printer screen, or try again in a moment.")
        mr.post(path, timeout=30)
        sent = "moonraker"
    after, t0 = s, time.time()
    while time.time() - t0 < 60:  # parking the head on pause / cancel can take a while
        time.sleep(1.0)
        after = gather_status(host, ctx.cfg, use_ws=True, ws_wait=1.0)
        if after["state"] in want:
            break
        # (no Moonraker retry: the K2's own pause/stop can take a while, a second sequence would collide)
    ok = after["state"] in want
    if ctx.json:
        ctx.emit({"ok": ok, "action": verb, "state": after["state"], "file": after.get("file"), "via": sent})
    elif ok:
        ctx.ok({"pause": "Paused", "resume": "Resumed", "cancel": "Print stopped"}[verb])
        ctx.say(" " + status_line(ctx.st, after))
    else:
        ctx.warn(f"sent {verb}, printer still reports '{after['state']}'")
    return EXIT_OK if ok else EXIT_ERR


def cmd_pause(ctx: Ctx):
    return _simple_action(ctx, "/printer/print/pause", "pause", ("printing",), ws_params={"pause": 1})


def cmd_resume(ctx: Ctx):
    return _simple_action(ctx, "/printer/print/resume", "resume", ("paused",),
                          confirm=None if not ctx.args.confirm else "Resume {file}?", ws_params={"pause": 0})


def cmd_stop(ctx: Ctx):
    return _simple_action(ctx, "/printer/print/cancel", "cancel", ACTIVE_STATES,
                          confirm="Stop {file} at {pct:.0f}%? This cannot be resumed.", ws_params={"stop": 1})


def cmd_estop(ctx: Ctx):
    host = ctx.host()
    ctx.confirm("EMERGENCY STOP: halts all motors and heaters right now; the printer then needs `creality restart`. Continue?")
    Moonraker(host).post("/printer/emergency_stop", timeout=10)
    if ctx.json:
        ctx.emit({"ok": True, "action": "emergency_stop"})
    else:
        ctx.ok(ctx.st("Emergency stop sent.", "red", "bold") + " Run `creality restart` when it is safe.")
    return EXIT_OK


def cmd_restart(ctx: Ctx):
    host = ctx.host()
    confirm_idle(host, ctx.cfg, "restart the firmware")
    ctx.confirm("Restart the printer firmware (Klipper)?")
    Moonraker(host).post("/printer/firmware_restart", timeout=20)
    if ctx.json:
        ctx.emit({"ok": True, "action": "firmware_restart"})
    else:
        ctx.ok("Firmware restart sent; it takes ~20 s to come back.")
    return EXIT_OK


def cmd_files(ctx: Ctx):
    mr = Moonraker(ctx.host())
    files = mr.files()
    if ctx.args.search:
        files = [f for f in files if ctx.args.search.lower() in f["path"].lower()]
    total = len(files)
    files = files[: ctx.args.limit] if ctx.args.limit else files
    extra = ws_file_info(ctx.host()) if files else {}
    for f in files:
        info = extra.get(f["path"]) or {}
        f["estimate_s"] = info.get("time_s") or time_from_name(f["path"])
        if info:
            f.update({k: v for k, v in info.items() if k != "time_s" and v})
    if ctx.json:
        ctx.emit({"ok": True, "count": total, "files": files})
        return EXIT_OK
    st = ctx.st
    print(st(f" {total} file(s) on the printer" + (f", newest {len(files)}" if len(files) < total else ""), "bold"))
    for f in files:
        when = dt.datetime.fromtimestamp(f.get("modified", 0)).strftime("%Y-%m-%d %H:%M")
        est = fmt_dur(f["estimate_s"]) if f["estimate_s"] else ""
        mat = f.get("material") or ""
        print(f" {st(when, 'grey')}  {fmt_size(f.get('size')):>9}  {est:>8}  {st(f'{mat:<5}', 'grey')} {f['path']}")
    return EXIT_OK


def cmd_delete(ctx: Ctx):
    host = ctx.host()
    mr = Moonraker(host)
    remote = find_remote(mr, ctx.args.file, strict=ctx.args.yes)
    s = gather_status(host, ctx.cfg, use_ws=True)
    if printer_busy(s) and s.get("file") == remote:
        raise CrealityError("that file is printing right now", EXIT_REFUSED)
    ctx.confirm(f"Delete {remote} from the printer?")
    mr.request("DELETE", "/server/files/gcodes/" + urllib.parse.quote(remote))
    if ctx.json:
        ctx.emit({"ok": True, "deleted": remote})
    else:
        ctx.ok(f"Deleted {remote}")
    return EXIT_OK


def cmd_download(ctx: Ctx):
    mr = Moonraker(ctx.host())
    remote = find_remote(mr, ctx.args.file)
    dest = ctx.args.dest or os.path.basename(remote)
    if os.path.isdir(dest):
        dest = os.path.join(dest, os.path.basename(remote))
    n = mr.download(remote, dest, ctx.progress("Downloading"))
    if ctx.json:
        ctx.emit({"ok": True, "file": remote, "path": os.path.abspath(dest), "bytes": n})
    else:
        ctx.ok(f"Saved {os.path.abspath(dest)} ({fmt_size(n)})")
    return EXIT_OK


def cmd_history(ctx: Ctx):
    mr = Moonraker(ctx.host())
    res = mr.get("/server/history/list", {"limit": ctx.args.limit, "order": "desc"}) or {}
    jobs = res.get("jobs", [])
    if ctx.json:
        ctx.emit({"ok": True, "count": res.get("count"), "jobs": jobs})
        return EXIT_OK
    st = ctx.st
    colours = {"completed": "green", "cancelled": "yellow", "error": "red", "in_progress": "cyan", "klippy_shutdown": "red"}
    print(st(f" Last {len(jobs)} of {res.get('count', '?')} jobs", "bold"))
    for j in jobs:
        when = dt.datetime.fromtimestamp(j.get("start_time") or 0).strftime("%Y-%m-%d %H:%M")
        fil = (j.get("filament_used") or 0) / 1000
        print(f" {st(when, 'grey')}  {st(j.get('status', '?'), colours.get(j.get('status'), 'grey')):<20} "
              f"{fmt_dur(j.get('print_duration')):>8}  {fil:6.1f} m  {j.get('filename')}")
    return EXIT_OK


def _gcode_guarded(ctx: Ctx, script: str, allow_while_printing: bool, desc: str):
    host = ctx.host()
    if not allow_while_printing:
        confirm_idle(host, ctx.cfg, desc)
    Moonraker(host).gcode(script, timeout=ctx.args.timeout if hasattr(ctx.args, "timeout") and ctx.args.timeout else 180)
    return host


def cmd_temp(ctx: Ctx):
    a = ctx.args
    if a.nozzle is None and a.bed is None and a.chamber is None:
        raise CrealityError("give --nozzle, --bed and/or --chamber (°C, 0 = off)", EXIT_USAGE)
    host = ctx.host()
    snap = ws_snapshot(host, 1.5)
    limits = {"nozzle": _f(snap.get("maxNozzleTemp"), 300), "bed": _f(snap.get("maxBedTemp"), 110), "chamber": _f(snap.get("maxBoxTemp"), 60)}
    cmds = []
    for k, val, g in (("nozzle", a.nozzle, "M104 S{}"), ("bed", a.bed, "M140 S{}"), ("chamber", a.chamber, "M141 S{}")):
        if val is None:
            continue
        if val < 0 or val > limits[k]:
            raise CrealityError(f"{k} {val}°C is outside 0-{limits[k]:.0f}°C", EXIT_USAGE)
        cmds.append(g.format(int(val)))
    heating = any(v for v in (a.nozzle, a.bed, a.chamber) if v)
    if heating:
        ctx.confirm("Heat the printer (" + ", ".join(cmds) + ")?")
    s = gather_status(host, ctx.cfg, use_ws=True)
    if printer_busy(s) and not a.force:
        raise CrealityError("refusing to change temperatures while the printer is busy", EXIT_REFUSED,
                            hint="Pass --force to override (heaters only).")
    Moonraker(host).gcode("\n".join(cmds))
    if ctx.json:
        ctx.emit({"ok": True, "gcode": cmds})
    else:
        ctx.ok("Set " + ", ".join(cmds))
    return EXIT_OK


def cmd_cool(ctx: Ctx):
    host = ctx.host()
    s = gather_status(host, ctx.cfg, use_ws=True)
    if printer_busy(s) and not ctx.args.force:
        raise CrealityError("refusing to switch heaters off while the printer is busy (it would ruin the job)", EXIT_REFUSED,
                            hint="Use `creality stop` to end the print, or --force.")
    Moonraker(host).gcode("M104 S0\nM140 S0\nM141 S0")
    if ctx.json:
        ctx.emit({"ok": True})
    else:
        ctx.ok("Heaters off (nozzle, bed, chamber)")
    return EXIT_OK


def cmd_light(ctx: Ctx):
    host = ctx.host()
    want = ctx.args.state
    if want == "toggle":
        snap = ws_snapshot(host, 1.5)
        want = "off" if snap.get("lightSw") else "on"
    val = 1 if want == "on" else 0
    via = "ws"
    try:
        with CrealityWS(host) as ws:
            ws.set({"lightSw": val})
    except CrealityError:
        via = "gcode"
        Moonraker(host).gcode(f"SET_PIN PIN=LED VALUE={val}")
    if ctx.json:
        ctx.emit({"ok": True, "light": want, "via": via})
    else:
        ctx.ok(f"Light {want}")
    return EXIT_OK


def cmd_fan(ctx: Ctx):
    a = ctx.args
    sets = [(name, idx, pct) for name, idx, pct in (("part", 0, a.part), ("case", 1, a.case), ("aux", 2, a.aux)) if pct is not None]
    if not sets:
        raise CrealityError("give --part, --case and/or --aux in percent (0-100)", EXIT_USAGE)
    cmds = []
    for name, idx, pct in sets:
        if not 0 <= pct <= 100:
            raise CrealityError(f"{name} fan {pct}% is outside 0-100", EXIT_USAGE)
        cmds.append(f"M106 P{idx} S{int(round(pct * 2.55))}")
    Moonraker(ctx.host()).gcode("\n".join(cmds))
    if ctx.json:
        ctx.emit({"ok": True, "gcode": cmds})
    else:
        ctx.ok("Fans: " + ", ".join(f"{n} {p:g}%" for n, _, p in sets))
    return EXIT_OK


def cmd_speed(ctx: Ctx):
    """Show or set the speed mode. During the start calibration the request is cached and applied afterwards."""
    host = ctx.host()
    if not ctx.args.mode:
        s = gather_status(host, ctx.cfg)
        out = {"ok": True, "speed": s.get("speed"), "pending": s.get("speed_pending"), "state": s["state"]}
        if ctx.json:
            ctx.emit(out)
        else:
            ctx.say("Speed: " + ((s.get("speed") or {}).get("label") or f"{s.get('speed_pct') or '?'}%"))
        return EXIT_OK
    want = parse_speed(ctx.args.mode)
    s = gather_status(host, ctx.cfg)
    if s["state"] not in ACTIVE_STATES:
        raise CrealityError(f"nothing is printing (printer is {s['state']})", EXIT_REFUSED,
                            hint="Pick the speed when you start: `creality print part.stl --speed silent`.")
    label = SPEED_LABELS.get(want["name"], want["name"])
    if s["state"] == "printing" and not in_print_phase(s):
        spawn_speed_guard(host, s.get("file") or "", want)
        msg = f"Still calibrating: {label} is cached and gets set as soon as the first layer starts."
        ctx.emit({"ok": True, "speed": want, "status": "waiting"}) if ctx.json else ctx.ok(msg)
        return EXIT_OK
    pend = pending_speed_for(host, "")
    if pend and pend.get("status") == "waiting":  # an explicit choice now beats an older cached request
        pend.update(status="superseded", at=time.time())
        _save_pending(pend)
    via = apply_speed(host, want)
    time.sleep(1.0)
    now = read_speed(ws_snapshot(host, 1.5))
    ok = speed_matches(now, want)
    if ctx.json:
        ctx.emit({"ok": ok, "speed": now, "requested": want, "via": via})
    elif ok:
        ctx.ok(f"Speed {label}")
    else:
        ctx.warn(f"sent {label}, printer reports {(now or {}).get('label', '?')}")
    return EXIT_OK if ok else EXIT_ERR


def cmd_home(ctx: Ctx):
    ctx.confirm("Home all axes (the bed and print head will move)?")
    _gcode_guarded(ctx, "G28", False, "home")
    if ctx.json:
        ctx.emit({"ok": True})
    else:
        ctx.ok("Homed")
    return EXIT_OK


SAFE_GCODE = {  # read-only / harmless; everything else asks first and is refused during a print without --force
    "M105", "M114", "M115", "M117", "M118", "M119", "M220", "M221", "M106", "M107", "RESPOND", "STATUS", "HELP",
    "GET_POSITION", "QUERY_ENDSTOPS", "QUERY_PROBE", "QUERY_FILAMENT_SENSOR", "QUERY_ADC", "M503", "ECHO",
}


def gcode_commands(script: str) -> list:
    """Command words the way Klipper reads them: 'N1 G1X5' -> G1, 'set_heater_temperature ...' -> SET_HEATER_TEMPERATURE."""
    out = []
    for line in script.replace(";", "\n;").splitlines():
        line = line.split(";", 1)[0].strip()
        line = re.sub(r"^[Nn]\d+\s*", "", line)
        if not line:
            continue
        m = re.match(r"([A-Za-z]\d+(?:\.\d+)?)", line)
        word = m.group(1) if m and not re.match(r"[A-Za-z]\d+[A-Za-z_]{2,}", line) else line.split()[0]
        out.append(word.upper())
    return out


PRINT_START_GCODE = {"SDCARD_PRINT_FILE", "M23", "M24", "M32", "START_PRINT", "PRINT_PREPARED", "SDCARD_RESET_FILE",
                     "BOX_START_PRINT", "PRINT_CALIBRATION"}


HEATER_GCODE = {"M104", "M140", "M141", "M109", "M190", "M191", "SET_HEATER_TEMPERATURE", "M106", "M107", "M220", "M221"}


def gcode_starts_print(script: str) -> bool:
    return any(c in PRINT_START_GCODE for c in gcode_commands(script))


def gcode_risky(script: str) -> bool:
    return any(c not in SAFE_GCODE for c in gcode_commands(script))


def cmd_gcode(ctx: Ctx):
    script = "\n".join(ctx.args.script)
    if gcode_starts_print(script):
        raise CrealityError("raw G-code may not start a print: it would bypass the K2's own homing/levelling",
                            EXIT_REFUSED, hint="Use `creality start <file>` (Creality's own start route).")
    risky = gcode_risky(script)
    if risky:
        ctx.confirm(f"Send G-code to the printer?\n  {script}\n")
    host = ctx.host()
    cmds_used = gcode_commands(script)
    unsafe = [c for c in cmds_used if c not in SAFE_GCODE]
    if unsafe:
        s = gather_status(host, ctx.cfg, use_ws=True)
        if printer_busy(s) or s.get("printer_state_code") is None:
            not_heater = [c for c in unsafe if c not in HEATER_GCODE]
            if not_heater or not ctx.args.force:
                raise CrealityError(f"refusing {', '.join(unsafe)} while the printer is busy (or its state can't be "
                                    "confirmed)", EXIT_REFUSED,
                                    hint="While busy only harmless commands are sent; heater commands need --force.")
        else:
            confirm_idle(host, ctx.cfg, "send motion/config G-code")
    res = Moonraker(host).gcode(script, timeout=ctx.args.timeout)
    if ctx.json:
        ctx.emit({"ok": True, "result": res})
    else:
        ctx.ok(f"Sent: {script}" + (f"  → {res}" if res and res != "ok" else ""))
    return EXIT_OK


LOG_NOISE = re.compile(r"z_align_status|Stats \d|cmd_485_send_data_with_response|get response or timeout|buf_len|"
                       r"PRES_|STEP_TIME|STEP_DATA|Serial_485|data_send|retries = |stall mode|PROBE_|SYN_PROBE|"
                       r"phase change|record_z_pos|fade complete|_handle_hom|probe_prepare|get_step|PRTOUCH_MOVE|"
                       r"dynamically_modify_pid|Updating File List")


def cmd_logs(ctx: Ctx):
    """Tail of the printer's own logs (read-only), with the chatty lines filtered out."""
    a = ctx.args
    host = ctx.host()
    name = {"klippy": "klippy.log", "moonraker": "moonraker.log"}[a.which]
    url = f"http://{host}:{MOONRAKER_PORT}/server/files/logs/{name}"
    want_bytes = max(64 * 1024, min(8 * 1024 * 1024, a.lines * (2000 if not a.raw else 400)))
    try:
        req = urllib.request.Request(url, headers={"Range": f"bytes=-{want_bytes}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise CrealityError(f"cannot read {name} from the printer ({e})", EXIT_OFFLINE)
    lines = data.decode("utf-8", "replace").splitlines()[1:]  # first line is probably cut
    if not a.raw:
        lines = [ln for ln in lines if not LOG_NOISE.search(ln)]
    if a.grep:
        try:
            rx = re.compile(a.grep, re.I)
        except re.error as e:
            raise CrealityError(f"bad --grep pattern: {e}", EXIT_USAGE)
        lines = [ln for ln in lines if rx.search(ln)]
    lines = [ln[:a.width] for ln in lines[-a.lines:]]
    if ctx.json:
        ctx.emit({"ok": True, "log": name, "lines": lines, "note": "timestamps are the printer's own clock"})
    else:
        for ln in lines:
            colour = "red" if "[ERROR]" in ln or "error" in ln.lower() else "yellow" if "[WARNING]" in ln else None
            print(ctx.st(ln, colour) if colour else ln)
    return EXIT_OK


def cmd_info(ctx: Ctx):
    host = ctx.host()
    mr = Moonraker(host)
    pinfo = mr.get("/printer/info") or {}
    sinfo = {}
    try:
        sinfo = mr.get("/server/info") or {}
    except CrealityError:
        pass
    snap = ws_snapshot(host, 2.0)
    cp = ctx.cp
    out = {
        "host": host, "name": (snap.get("hostname") or "").strip(), "model": model_name(snap.get("model")),
        "model_code": snap.get("model"), "hostname": pinfo.get("hostname"), "klipper": pinfo.get("software_version"),
        "klippy_state": pinfo.get("state"), "moonraker_api": sinfo.get("api_version_string"),
        "screen_firmware": (re.findall(r"DWIN sw ver:([^;]+)", snap.get("modelVersion") or "") or [snap.get("modelVersion")])[0],
        "cpu": pinfo.get("cpu_info"),
        "nozzle_diameter": None, "limits": {"nozzle": snap.get("maxNozzleTemp"), "bed": snap.get("maxBedTemp"),
                                            "chamber": snap.get("maxBoxTemp")},
        "cfs_connected": bool(snap.get("cfsConnect")) if "cfsConnect" in snap else None,
        "ai_detection": snap.get("aiDetection"), "web_ui": f"http://{host}:{WEB_PORT}",
        "creality_print": {"version": cp.get("full_version"), "exe": cp.get("exe")},
        "bed_size": BED_SIZES.get(model_name(snap.get("model"))),
    }
    try:
        out["nozzle_diameter"] = mr.query(["extruder"]).get("extruder", {}).get("nozzle_diameter")
    except CrealityError:
        pass
    if ctx.json:
        ctx.emit({"ok": True, **out})
        return EXIT_OK
    st = ctx.st
    print(st(f" {out['name'] or out['hostname']} · {out['model']} ({out['model_code']})", "bold"))
    rows = [("Address", host), ("Hostname", out["hostname"]), ("Klipper", out["klipper"]),
            ("Moonraker", out["moonraker_api"]), ("Screen", out["screen_firmware"]), ("CPU", out["cpu"]),
            ("Nozzle", f"{out['nozzle_diameter']} mm" if out["nozzle_diameter"] else None),
            ("Bed", "×".join(str(x) for x in out["bed_size"]) + " mm" if out["bed_size"] else None),
            ("Max temps", f"nozzle {out['limits']['nozzle']} · bed {out['limits']['bed']} · chamber {out['limits']['chamber']} °C"),
            ("CFS", None if out["cfs_connected"] is None else ("connected" if out["cfs_connected"] else "not connected")),
            ("Web UI", out["web_ui"]), ("Creality Print", f"{out['creality_print']['version']}")]
    for k, v in rows:
        if v:
            print(" " + st(f"{k:<15}", "grey") + str(v))
    return EXIT_OK


def cmd_profiles(ctx: Ctx):
    sl = Slicer(ctx.cp)
    model = ctx.args.model
    if not model:
        try:
            model = _printer_model(ctx, resolve_host(ctx.args, ctx.cfg, ctx.cp)) or "K2"
        except CrealityError:
            model = "K2"
    nozzle = f"{float(ctx.args.nozzle):.1f}"
    kind = ctx.args.kind
    names = sl.names(kind, model, None if kind == "machine" else nozzle)
    if ctx.args.search:
        names = [n for n in names if ctx.args.search.lower() in n.lower()]
    if ctx.json:
        ctx.emit({"ok": True, "kind": kind, "model": model, "nozzle": nozzle, "profiles": names})
        return EXIT_OK
    print(ctx.st(f" {len(names)} {kind} profile(s) for the {model}" + ("" if kind == "machine" else f" {nozzle} mm nozzle"), "bold"))
    for n in names:
        user = sl.index(kind)[n]["user"]
        short = n.split(" @")[0] if kind != "machine" else n
        print("  " + short + (ctx.st("  (your preset)", "cyan") if user else ""))
    return EXIT_OK


def cmd_config(ctx: Ctx):
    a = ctx.args
    if a.action == "show" or not a.action:
        cfg = dict(ctx.cfg)
        cfg["_file"] = CONFIG_FILE
        ctx.emit(cfg) if ctx.json else print(json.dumps(cfg, indent=2, ensure_ascii=False))
        return EXIT_OK
    if a.action == "set":
        if not a.key or a.value is None:
            raise CrealityError("usage: creality config set <host|filament|model> <value>", EXIT_USAGE)
        if a.key == "host":
            info = probe(a.value, 3.0)
            if not info["online"] and not a.force:
                raise CrealityError(f"{a.value} does not answer", EXIT_OFFLINE, hint="Pass --force to save it anyway.")
            remember_printer(ctx.cfg, {**info, "host": a.value}, make_default=True)
        elif a.key in ("filament", "model"):
            ctx.cfg[a.key] = a.value
        else:
            raise CrealityError(f"unknown key '{a.key}' (host, filament, model)", EXIT_USAGE)
        save_config(ctx.cfg)
        ctx.emit({"ok": True}) if ctx.json else ctx.ok(f"{a.key} = {a.value}")
        return EXIT_OK
    if a.action == "reset":
        ctx.confirm(f"Forget all saved printers and settings in {CONFIG_FILE}?")
        save_config({})
        ctx.emit({"ok": True}) if ctx.json else ctx.ok("Config cleared")
        return EXIT_OK
    raise CrealityError(f"unknown config action '{a.action}'", EXIT_USAGE)


def cmd_web(ctx: Ctx):
    url = f"http://{ctx.host()}:{WEB_PORT}"
    if ctx.json:
        ctx.emit({"ok": True, "url": url})
        return EXIT_OK
    import webbrowser
    webbrowser.open(url)
    ctx.ok(f"Opened {url}")
    return EXIT_OK


def cmd_dash(ctx: Ctx):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import dash  # separate module: only needed for the interactive dashboard
    return dash.run(ctx)


def cmd_install(ctx: Ctx):
    cp = find_creality_print()
    if ctx.json:
        ctx.emit({"ok": bool(cp), "installed": bool(cp), "creality_print": cp, "download": DOWNLOAD_URL})
        return EXIT_OK if cp else EXIT_NO_APP
    if cp:
        ctx.ok(f"Creality Print {cp['full_version']} is installed at {cp['exe']}")
        return EXIT_OK
    import webbrowser
    webbrowser.open(DOWNLOAD_URL)
    ctx.say(f"Opened {DOWNLOAD_URL} - install Creality Print, then run `creality doctor`.")
    return EXIT_NO_APP


# --------------------------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------------------------

HELP_EPILOG = """
examples:
  creality detect                      find your printer (from Creality Print, or --scan the LAN)
  creality status                      what is it doing right now
  creality watch --until-done          live "Printing... [42% Done]" until the print ends
  creality slice part.stl --layer 0.2 --infill 20 --supports
  creality print part.stl              slice + upload + start (asks first)
  creality send part.gcode             upload only;  creality start part.gcode  to begin
  creality pause | resume | stop       control the current print
  creality files / history / info / light on / temp --bed 60 / cool / doctor

agents: add --json to any command; anything that moves or heats the printer needs --yes
once the user has said so. Exit codes: 0 ok, 1 error, 2 usage, 3 no Creality Print,
4 printer offline, 5 refused/needs --yes, 6 print ended cancelled or failed.
"""


def add_slice_opts(p):
    g = p.add_argument_group("slicing")
    g.add_argument("--layer", type=float, help="layer height in mm (picks the nearest stock process, e.g. 0.12/0.16/0.2/0.24/0.28)")
    g.add_argument("--filament", help='filament profile, e.g. "Hyper PLA", "CR-PLA", "Generic PETG" (see `creality profiles filament`)')
    g.add_argument("--process", help="exact process profile name instead of --layer")
    g.add_argument("--infill", type=float, help="sparse infill density in %%")
    g.add_argument("--supports", nargs="?", const="tree", choices=["tree", "normal"], help="enable supports (tree by default)")
    g.add_argument("--brim", type=float, help="brim width in mm (0 = no brim)")
    g.add_argument("--walls", type=int, help="number of walls")
    g.add_argument("--copies", type=int, default=1, help="put N copies on the plate (the slicer arranges them)")
    g.add_argument("--scale", type=float, default=100.0, help="scale the model, in percent (e.g. 120)")
    g.add_argument("--nozzle-temp", type=int, help="nozzle temperature °C")
    g.add_argument("--bed-temp", type=int, help="bed temperature °C")
    g.add_argument("--set", action="append", metavar="KEY=VALUE", help="any slicer setting, repeatable (e.g. --set top_shell_layers=5)")
    g.add_argument("--model", help="printer model to slice for (default: the connected printer, else K2)")
    g.add_argument("--nozzle", default="0.4", help="nozzle diameter (default 0.4)")
    g.add_argument("--project-settings", action="store_true", help="for .3mf projects: keep the settings saved inside the project")
    g.add_argument("--out", help="folder for the sliced G-code (default: next to the model)")
    g.add_argument("--color", help="filament colour for the preview thumbnail, e.g. #000000 (default: black)")
    g.add_argument("--no-thumbnail", action="store_true", help="don't render the preview image for the printer screen")
    g.add_argument("--preview", nargs="?", const="auto", help="also save the 300 px preview PNG (default: next to the G-code)")
    g.add_argument("--no-support-check", action="store_true", help="skip the [!] supports suggestion")
    g.add_argument("--support-angle", type=float, default=30.0, help="overhang angle from flat that needs support (default 30)")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output (for scripts and AI agents)")
    common.add_argument("--printer", "--host", dest="printer", help="printer IP/hostname or saved name (default: saved default)")
    common.add_argument("--yes", "-y", action="store_true", help="don't ask for confirmation")
    common.add_argument("--no-color", action="store_true", help="no colours")
    common.add_argument("--ascii", action="store_true", help="plain ASCII drawing characters")

    sub_common = argparse.ArgumentParser(add_help=False)  # same options; SUPPRESS keeps values given before the command
    sub_common.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sub_common.add_argument("--printer", "--host", dest="printer", default=argparse.SUPPRESS)
    sub_common.add_argument("--yes", "-y", action="store_true", default=argparse.SUPPRESS)
    sub_common.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS)
    sub_common.add_argument("--ascii", action="store_true", default=argparse.SUPPRESS)

    p = argparse.ArgumentParser(prog="creality", allow_abbrev=False,
                                description="Control a Creality K2-family printer from the terminal.",
                                epilog=HELP_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter, parents=[common])
    p.add_argument("--version", action="version", version=f"creality-cli {VERSION}")
    sub = p.add_subparsers(dest="cmd", metavar="<command>")

    def add(name, func, help_, aliases=()):
        sp = sub.add_parser(name, help=help_, parents=[sub_common], aliases=list(aliases), allow_abbrev=False,
                            description=help_.replace("%%", "%"))
        sp.set_defaults(func=func)
        return sp

    add("logo", cmd_logo, "show the logo")
    sp = add("doctor", cmd_doctor, "check Creality Print, profiles, printer connection")
    sp.add_argument("--slice-test", action="store_true", help="also slice a 20 mm test cube")
    sp = add("detect", cmd_detect, "find printers (Creality Print's list, saved ones, or a LAN scan)", aliases=("discover",))
    sp.add_argument("--scan", action="store_true", help="scan the local network as well")
    sp = add("status", cmd_status, "printer state, progress, temperatures", aliases=("st",))
    sp.add_argument("--line", action="store_true", help="just the one-line summary")
    sp.add_argument("--fast", action="store_true", help="skip the Creality websocket (no time-left/light/fans)")
    sp = add("watch", cmd_watch, 'live progress: "Printing... [42%% Done]"', aliases=("progress",))
    sp.add_argument("--interval", type=float, default=5.0, help="seconds between updates (default 5)")
    sp.add_argument("--until-done", action="store_true", help="exit when the print finishes (exit 0) or fails (exit 6)")
    sp.add_argument("--timeout", type=float, default=0, help="stop watching after N seconds")
    sp.add_argument("--heartbeat", type=float, default=60, help="non-TTY: print a line at least every N seconds")
    sp.add_argument("--once", action="store_true", help="print one line and exit")
    sp.add_argument("--notify", action="store_true", help="desktop notification when the print finishes, pauses or fails")
    sp = add("slice", cmd_slice, "slice STL/3MF/OBJ/STEP to G-code with Creality Print's engine")
    sp.add_argument("models", nargs="+", help="model file(s); several files go on one plate")
    add_slice_opts(sp)
    sp = add("print", cmd_print, "slice if needed and open it in Creality Print to start (the CLI checks first)")
    sp.add_argument("target", help="model (.stl/.3mf/...), local .gcode, or a file already on the printer")
    sp.add_argument("--name", help="file name on the printer")
    sp.add_argument("--overwrite", action="store_true", help="replace a printer file with the same name")
    sp.add_argument("--watch", action="store_true", help="follow the progress until it is done")
    sp.add_argument("--notify", action="store_true", help="with --watch: desktop notification at the end")
    sp.add_argument("--force", action="store_true", help="skip the filament / model-fit checks")
    sp.add_argument("--via", choices=["auto", "ws", "moonraker"], default="auto",
                    help="how to start the job: Creality websocket like Creality Print (auto/ws) or Moonraker")
    sp.add_argument("--dry-run", action="store_true", help="check, slice and estimate, but don't upload or start")
    sp.add_argument("--direct", action="store_true", help="start/upload from the CLI itself instead of handing the file to Creality Print (locked after the 2026-12-10 incident)")
    sp.add_argument("--speed", help="speed mode for this print: silent, stable (50), standard (100), ultra (125) or a %%; "
                                    "applied after the start calibration")
    add_slice_opts(sp)
    sp = add("send", cmd_send, "prepare G-code (or a model) and open it in Creality Print to send", aliases=("upload",))
    sp.add_argument("file")
    sp.add_argument("--speed", help="with --start: speed mode (silent, stable, standard, ultra or a %%)")
    sp.add_argument("--direct", action="store_true", help="start/upload from the CLI itself instead of handing the file to Creality Print (locked after the 2026-12-10 incident)")
    sp.add_argument("--name", help="file name on the printer")
    sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--start", action="store_true", help="start printing it right away (asks first)")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--via", choices=["auto", "ws", "moonraker"], default="auto")
    add_slice_opts(sp)
    sp = add("trial", cmd_trial, "test the whole path: send + start, then cancel before anything is printed (asks first)")
    sp.add_argument("target", help="model, local .gcode, or a file already on the printer")
    sp.add_argument("--hold", type=float, default=5.0, help="seconds to let the printer prepare before cancelling (default 5)")
    sp.add_argument("--name", help="file name on the printer")
    sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--via", choices=["auto", "ws", "moonraker"], default="auto")
    add_slice_opts(sp)
    add("unlock-starts", cmd_unlock_starts, "lift the print-start lock (owner only, interactive)")
    sp = add("start", cmd_start, "start a file that is already on the printer (asks first)")
    sp.add_argument("file", help="file name on the printer (a unique part of it is enough)")
    sp.add_argument("--speed", help="speed mode: silent, stable, standard, ultra or a %% (applied after calibration)")
    sp.add_argument("--direct", action="store_true", help="start/upload from the CLI itself instead of handing the file to Creality Print (locked after the 2026-12-10 incident)")
    sp.add_argument("--watch", action="store_true")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--via", choices=["auto", "ws", "moonraker"], default="auto")
    add_slice_opts(sp)
    sp = add("pause", cmd_pause, "pause the current print")
    sp.add_argument("--via", choices=["auto", "ws", "moonraker"], default="auto")
    sp = add("resume", cmd_resume, "resume a paused print")
    sp.add_argument("--confirm", action="store_true", help="ask before resuming")
    sp.add_argument("--power-loss", dest="confirm_power_loss", action="store_true",
                    help="allow resuming a job that was interrupted by a power loss")
    sp.add_argument("--via", choices=["auto", "ws", "moonraker"], default="auto")
    sp = add("stop", cmd_stop, "cancel the current print (asks first)", aliases=("cancel",))
    sp.add_argument("--via", choices=["auto", "ws", "moonraker"], default="auto")
    add("estop", cmd_estop, "EMERGENCY stop: motors and heaters off now (asks first)")
    add("restart", cmd_restart, "restart the printer firmware (asks first)")
    sp = add("files", cmd_files, "list G-code files on the printer", aliases=("ls",))
    sp.add_argument("search", nargs="?", help="only names containing this")
    sp.add_argument("--limit", type=int, default=25, help="show the newest N (0 = all)")
    sp = add("delete", cmd_delete, "delete a file from the printer (asks first)", aliases=("rm",))
    sp.add_argument("file")
    sp = add("download", cmd_download, "copy a G-code file from the printer to this PC")
    sp.add_argument("file")
    sp.add_argument("dest", nargs="?")
    sp = add("history", cmd_history, "recent print jobs")
    sp.add_argument("--limit", type=int, default=10)
    sp = add("temp", cmd_temp, "set temperatures (0 = off)")
    sp.add_argument("--nozzle", type=float)
    sp.add_argument("--bed", type=float)
    sp.add_argument("--chamber", type=float)
    sp.add_argument("--force", action="store_true", help="allow during a print")
    sp = add("cool", cmd_cool, "switch all heaters off")
    sp.add_argument("--force", action="store_true", help="allow during a print")
    sp = add("light", cmd_light, "chamber light on/off/toggle")
    sp.add_argument("state", choices=["on", "off", "toggle"])
    sp = add("fan", cmd_fan, "set fan speeds in percent")
    sp.add_argument("--part", type=float, help="part-cooling fan %%")
    sp.add_argument("--case", type=float, help="chamber/case fan %%")
    sp.add_argument("--aux", type=float, help="side auxiliary fan %%")
    sp = add("speed", cmd_speed, "speed mode: silent | stable (50) | standard (100) | ultra (125) | <percent>")
    sp.add_argument("mode", nargs="?", help="silent/still, stable/stabil, standard, ultra/ultraschnell, or 10-300; empty = show")
    sp = sub.add_parser("speed-guard", parents=[sub_common])  # internal: applies a cached speed after calibration
    sp.set_defaults(func=cmd_speed_guard)
    sp.add_argument("--interval", type=float, default=float(os.environ.get("CREALITY_GUARD_INTERVAL") or 8.0))
    sp.add_argument("--max-wait", type=float, default=4 * 3600)
    sp = add("home", cmd_home, "home all axes (asks first)")
    sp.add_argument("--force", action="store_true")
    sp = add("gcode", cmd_gcode, "send raw G-code / Klipper commands")
    sp.add_argument("script", nargs="+", help='e.g. "M117 hello"  or  "G28" "G1 Z50"')
    sp.add_argument("--timeout", type=float, default=180)
    sp.add_argument("--force", action="store_true")
    add("info", cmd_info, "printer model, firmware, limits")
    sp = add("logs", cmd_logs, "the printer's own klippy / moonraker log, noise filtered (read-only)")
    sp.add_argument("which", nargs="?", default="klippy", choices=["klippy", "moonraker"])
    sp.add_argument("--lines", type=int, default=80, help="how many lines (default 80)")
    sp.add_argument("--grep", help="only lines matching this regular expression (case-insensitive)")
    sp.add_argument("--raw", action="store_true", help="don't filter the chatty sensor/bus lines")
    sp.add_argument("--width", type=int, default=400, help="cut lines to this many characters")
    sp = add("supports", cmd_supports, "where would the model print in mid-air? areas + positions, optional preview")
    sp.add_argument("models", nargs="+")
    sp.add_argument("--angle", type=float, default=30.0, help="overhang angle from flat that needs support (default 30)")
    sp.add_argument("--preview", nargs="?", const="auto", help="render the areas to a PNG (default: <model>_supports.png)")
    sp.add_argument("--open", action="store_true", help="open the preview after rendering")
    sp.add_argument("--quiet", action="store_true", help="don't list the bridges")
    sp = add("profiles", cmd_profiles, "list Creality Print's slicer profiles")
    sp.add_argument("kind", nargs="?", default="filament", choices=["filament", "process", "machine"])
    sp.add_argument("--model", help="printer model (default: yours)")
    sp.add_argument("--nozzle", default="0.4")
    sp.add_argument("--search")
    sp = add("config", cmd_config, "show/set saved settings (host, default filament, model)")
    sp.add_argument("action", nargs="?", choices=["show", "set", "reset"])
    sp.add_argument("key", nargs="?")
    sp.add_argument("value", nargs="?")
    sp.add_argument("--force", action="store_true")
    add("web", cmd_web, "open the printer's web interface")
    sp = add("dash", cmd_dash, "full-screen live dashboard (keys: p pause, r resume, s stop, l light, q quit)")
    sp.add_argument("--interval", type=float, default=2.0, help="seconds between updates")
    sp.add_argument("--seconds", type=float, default=0, help="close by itself after N seconds (demo / kiosk)")
    add("install", cmd_install, "check for Creality Print, open the download page if missing")
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    ctx = Ctx(args)
    if not getattr(args, "func", None):
        if not ctx.json:
            print(logo(ctx.st) + "\n")
        parser.print_help()
        return EXIT_OK
    try:
        return args.func(ctx) or EXIT_OK
    except CrealityError as e:
        if ctx.json:
            print(json.dumps({"ok": False, "error": str(e), "hint": e.hint, "exit_code": e.code}, ensure_ascii=False))
        else:
            sys.stdout.flush()
            print(ctx.st("✗ ", "red") + str(e), file=sys.stderr)
            if e.hint:
                print(ctx.st("  " + e.hint, "grey"), file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        if not ctx.json:
            print(ctx.st("\ninterrupted", "yellow"), file=sys.stderr)
        return 130
    except Exception as e:  # noqa: BLE001 - agents need a JSON answer even for bugs
        if not ctx.json:
            raise
        import traceback
        tb = traceback.extract_tb(e.__traceback__)[-1]
        print(json.dumps({"ok": False, "error": f"internal error: {type(e).__name__}: {e}",
                          "where": f"{os.path.basename(tb.filename)}:{tb.lineno} {tb.name}",
                          "hint": "This is a bug in the creality CLI. Nothing further was sent to the printer by this "
                                  "command after the error. Report the command and this message.",
                          "exit_code": EXIT_ERR}, ensure_ascii=False))
        return EXIT_ERR


if __name__ == "__main__":
    sys.exit(main())
