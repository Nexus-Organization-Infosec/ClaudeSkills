"""`creality dash`: full-screen live dashboard for the printer, for humans at a terminal.

Polls in a background thread so keys stay responsive. Keys: p pause, r resume, s stop (asks y/N),
l light, q / Esc quit. Uses the alternate screen buffer, restores the terminal on exit.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from collections import deque

import creality as C

SPARK = "▁▂▃▄▅▆▇█"


def spark(values, top: float, width: int) -> str:
    vals = list(values)[-width:]
    if not vals:
        return ""
    top = max(top, max(vals), 1.0)
    return "".join(SPARK[min(len(SPARK) - 1, max(0, int(v / top * (len(SPARK) - 1) + 0.5)))] for v in vals)


class Keys:
    """Non-blocking single-key reader for Windows consoles and POSIX terminals."""

    def __enter__(self):
        self.win = os.name == "nt"
        if not self.win:
            import termios
            import tty
            self.fd = sys.stdin.fileno()
            self.old = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
        return self

    def __exit__(self, *exc):
        if not self.win:
            import termios
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)

    def get(self, timeout: float) -> str | None:
        end = time.time() + timeout
        if self.win:
            import msvcrt
            while time.time() < end:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x00", "\xe0"):  # arrow/function keys come as two codes
                        msvcrt.getwch()
                        return None
                    return ch
                time.sleep(0.03)
            return None
        import select
        r, _, _ = select.select([sys.stdin], [], [], max(0.0, timeout))
        return sys.stdin.read(1) if r else None


class Poller(threading.Thread):
    def __init__(self, host: str, cfg: dict, interval: float):
        super().__init__(daemon=True)
        self.host, self.cfg, self.interval = host, cfg, interval
        self.status: dict | None = None
        self.error: str | None = None
        self.hist = {k: deque(maxlen=120) for k in ("nozzle", "bed", "chamber")}
        self.updated = 0.0
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()

    def run(self):
        while not self.stop_flag.is_set():
            try:
                s = C.gather_status(self.host, self.cfg, use_ws=True, ws_wait=1.0)
                with self.lock:
                    self.status, self.error, self.updated = s, None, time.time()
                    for k in self.hist:
                        v = s["temps"][k][0]
                        if v is not None:
                            self.hist[k].append(v)
            except C.CrealityError as e:
                with self.lock:
                    self.error = str(e)
            self.stop_flag.wait(self.interval)


def wordmark(st: C.Style, width: int) -> list:
    rows = C._LOGO_ART[C._MARK_ROWS:]
    rows = [r for r in rows if r.strip()]
    if width < C._LOGO_WIDTH + 2:
        return [st("  CREALITY", "green", "bold") + st("  K2 dashboard", "grey")]
    out = []
    for line in rows:
        out.append("".join(ch if ch == " " else st(ch, "bold") if ch in "@%#" else st(ch, "dim") if ch in ".:"
                           else st(ch) for ch in line))
    return out


def render(st: C.Style, s: dict | None, err: str | None, hist: dict, note: str, width: int, height: int,
           updated: float) -> list:
    w = max(40, width - 2)
    lines = wordmark(st, width) + [""]
    if s is None:
        lines.append(st(" connecting to the printer…", "grey") if not err else st(" " + err, "red"))
        return lines
    p = s["printer"]
    title = " · ".join(x for x in (p.get("name"), p.get("model"), p.get("host")) if x)
    clock = time.strftime("%H:%M:%S")
    lines.append(" " + st(title, "bold") + " " * max(1, w - len(title) - len(clock) - 1) + st(clock, "grey"))
    lines.append(" " + st("─" * (w - 1), "grey"))
    state = s["state"]
    word, colour = C.STATE_WORDS.get("preparing" if s.get("phase") == "preparing" else state, (state.capitalize(), "red"))
    pct = 100.0 if state == "complete" else s["progress"]
    if state in C.ACTIVE_STATES or state == "complete":
        lines.append(" " + st(word, colour, "bold") + " " + st(f"[{pct:.0f}% Done]", "bold"))
        barw = w - 2
        filled = int(round(barw * pct / 100))
        big = st("█" * filled, "green") + st("░" * (barw - filled), "grey")
        lines += [" " + big, " " + big]
        if s.get("file"):
            lines.append(" " + st("file   ", "grey") + s["file"])
        bits = []
        if s.get("layer") and s.get("layers"):
            bits.append(f"layer {s['layer']}/{s['layers']}")
        bits.append(f"elapsed {C.fmt_dur(s.get('elapsed_s'))}")
        if s.get("remaining_s") is not None and state != "complete":
            bits.append(st(f"left {C.fmt_dur(s['remaining_s'])}", "green") + st(f"  done ~{s.get('eta')}", "grey"))
        lines.append(" " + st("   ·   ", "grey").join(bits))
        if s.get("phase") == "preparing":
            lines.append(" " + st("the printer runs its self-check, levelling and heating first (about 4 min)", "grey"))
    else:
        lines.append(" " + st(word, colour, "bold") + st("  ·  nothing printing" if state == "standby" else "", "grey"))
        if s.get("file") and state in ("cancelled", "error"):
            lines.append(" " + st("last   ", "grey") + s["file"])
        lines += ["", ""]
    lines.append("")
    t = s["temps"]
    sw = max(10, min(60, w - 34))
    floors = {"nozzle": 250.0, "bed": 100.0, "chamber": 60.0}  # scale for the sparklines when nothing is heating
    for label, key in (("Nozzle", "nozzle"), ("Bed", "bed"), ("Chamber", "chamber")):
        cur, tgt = t[key]
        if cur is None:
            continue
        tgt_txt = f"/ {tgt:>3.0f}" if tgt else "     "
        heat = "orange" if tgt and cur < tgt - 3 else "green" if tgt else "grey"
        lines.append(" " + st(f"{label:<8}", "grey") + st(f"{cur:6.1f}", "bold") + f" {tgt_txt} °C   "
                     + st(spark(hist[key], max((tgt or 0) * 1.05, floors[key] if not tgt else 0), sw), heat))
    extras = []
    if s.get("fans"):
        extras.append("fans " + " ".join(f"{k} {v}%" for k, v in s["fans"].items()))
    if s.get("light") is not None:
        extras.append("light " + ("on" if s["light"] else "off"))
    if s.get("speed_pct"):
        extras.append(f"speed {s['speed_pct']}%")
    if s.get("filament_detected") is not None:
        extras.append("filament " + ("loaded" if s["filament_detected"] else st("not detected", "yellow")))
    lines.append("")
    lines.append(" " + st(" · ", "grey").join(extras))
    if s.get("error"):
        lines.append(" " + st(f"printer error {s['error'].get('code')}: {s['error'].get('value') or ''}", "red"))
    if err:
        lines.append(" " + st(f"(connection trouble: {err})", "yellow"))
    if getattr(C, "start_lock_reason", None) and C.start_lock_reason():
        lines.append(" " + st("print starts are locked (see creality unlock-starts)", "red"))
    lines.append("")
    keys = [("p", "pause"), ("r", "resume"), ("s", "stop"), ("l", "light"), ("q", "quit")]
    lines.append(" " + "  ".join(st(f"[{k}]", "cyan", "bold") + " " + v for k, v in keys)
                 + st(f"   updated {max(0, int(time.time() - updated))}s ago" if updated else "", "grey"))
    if note:
        lines.append(" " + st(note, "yellow"))
    return lines[: max(1, height - 1)]


def _act(host: str, verb: str) -> str:
    """Key actions use the Creality websocket only (exactly what Creality Print sends); never Moonraker."""
    ws_params = {"pause": {"pause": 1}, "resume": {"pause": 0}, "stop": {"stop": 1}}
    try:
        if verb == "light":
            on = not bool(C.ws_snapshot(host, 1.2).get("lightSw"))
            with C.CrealityWS(host) as ws:
                ws.set({"lightSw": 1 if on else 0})
            return f"light {'on' if on else 'off'}"
        with C.CrealityWS(host) as ws:
            if verb == "resume" and C.power_loss_pending(ws.snapshot(wait=1.2)):
                return "this is a job interrupted by a power loss: resume it from the printer screen"
            ws.set(ws_params[verb])
        return {"pause": "pause sent", "resume": "resume sent", "stop": "stop sent"}[verb]
    except (C.CrealityError, OSError, ConnectionError) as e:
        return f"{verb} failed (nothing else was tried): {e}"


def run(ctx) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or ctx.json:
        raise C.CrealityError("dash needs an interactive terminal", C.EXIT_USAGE,
                              hint="For scripts and agents use `creality watch` or `creality status --json`.")
    host = ctx.host()
    st = ctx.st
    poll = Poller(host, ctx.cfg, max(1.0, ctx.args.interval))
    poll.start()
    note, note_t, confirm_stop = "", 0.0, False
    stop_at = time.time() + ctx.args.seconds if getattr(ctx.args, "seconds", 0) else None
    out = sys.stdout
    out.write("\x1b[?1049h\x1b[?25l")
    try:
        with Keys() as keys:
            while True:
                size = C.shutil.get_terminal_size((100, 40))
                with poll.lock:
                    s, err, hist, upd = poll.status, poll.error, poll.hist, poll.updated
                    frame = render(st, s, err, hist, note if time.time() - note_t < 8 else "", size.columns,
                                   size.lines, upd)
                out.write("\x1b[H" + "\n".join(line + "\x1b[K" for line in frame) + "\x1b[J")
                out.flush()
                if stop_at and time.time() >= stop_at:
                    break
                k = keys.get(0.5)
                if k is None:
                    continue
                k = k.lower()
                if confirm_stop:
                    confirm_stop = False
                    note, note_t = (_act(host, "stop"), time.time()) if k in ("y", "j") else ("stop cancelled", time.time())
                    continue
                if k in ("q", "\x1b", "\x03"):
                    break
                state = (s or {}).get("state")
                if k == "p":
                    note = _act(host, "pause") if state == "printing" else "nothing to pause"
                elif k == "r":
                    note = _act(host, "resume") if state == "paused" else "nothing to resume"
                elif k == "s":
                    if state in C.ACTIVE_STATES:
                        confirm_stop = True
                        note = f"Stop {s.get('file') or 'the print'} at {s['progress']:.0f}%? It can't be resumed. y/j = stop, any other key = keep printing"
                    else:
                        note = "nothing to stop"
                elif k == "l":
                    note = _act(host, "light")
                note_t = time.time() + (60 if confirm_stop else 0)
    except KeyboardInterrupt:
        pass
    finally:
        poll.stop_flag.set()
        out.write("\x1b[?25h\x1b[?1049l")
        out.flush()
    return C.EXIT_OK
