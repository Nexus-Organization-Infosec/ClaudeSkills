"""A fake Creality K2 for tests: Moonraker HTTP API + Creality websocket, with a simulated print.

    python fake_k2.py            # serves on 127.0.0.1, prints the two ports
    CREALITY_HOST=127.0.0.1 CREALITY_MOONRAKER_PORT=<m> CREALITY_WS_PORT=<w> python ../creality.py status

A started print runs for `print_seconds` (default 8 s) of wall time, can be paused, resumed and cancelled.
Only the endpoints the CLI uses are implemented.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


class FakePrinter:
    def __init__(self, print_seconds: float = 8.0, calib_seconds: float = 0.0):
        self.lock = threading.RLock()
        self.print_seconds = print_seconds
        self.calib_seconds = calib_seconds  # start calibration: no layers yet, speed forced to standard
        self.calib_until = 0.0
        self.calib_reset_done = True
        self.speed_mode = 0   # 1 = silent
        self.feed = 100       # setFeedratePct
        self.started_via = None
        self.cancelled_in_prep = False
        self.flicker = False  # during preparation, every 3rd poll looks idle on both channels (seen on a real K2)
        self._polls = 0
        self.files = {"3DBench_PLA_22m.gcode": b"; benchy\n", "old_part_PLA_1h2m3s.gcode": b"; old\n"}
        self.mtimes = {n: time.time() - 3600 * (i + 1) for i, n in enumerate(self.files)}
        self.state = "standby"
        self.filename = ""
        self.progress = 0.0
        self.run_started = 0.0
        self.done_before = 0.0
        self.gcode_log: list[str] = []
        self.light = 0
        self.filament = True
        self.nozzle = [24.0, 0.0]
        self.bed = [21.0, 0.0]
        self.history = []
        self._blink = False
        self.prev_klipper = None
        self.ignore_start = False  # simulate a printer that silently drops the start command
        self.malformed = False
        self.start_delay = 0.0
        self.power_loss = 0  # repoPlrStatus: a job interrupted by a power loss can be resumed
        self.start_requests = 0
        self.estopped = False

    # --- simulated clock -------------------------------------------------------------
    def tick(self):
        with self.lock:
            if self.state == "printing":
                now = time.time()
                if now < self.calib_until:
                    self.progress = 0.0
                    return
                if not self.calib_reset_done:  # like the K2: calibration ends at standard speed
                    self.calib_reset_done = True
                    self.speed_mode, self.feed = 0, 100
                frac = self.done_before + (now - max(self.run_started, self.calib_until)) / self.print_seconds
                self.progress = min(1.0, frac)
                if self.progress >= 1.0:
                    self.state = "complete"
                    self.history.insert(0, {"filename": self.filename, "status": "completed", "start_time": time.time() - self.print_seconds,
                                            "print_duration": self.print_seconds, "filament_used": 1234.0})
                    self.nozzle[1] = self.bed[1] = 0.0

    def start(self, name):
        with self.lock:
            if name not in self.files:
                raise KeyError(name)
            if self.state in ("printing", "paused"):
                raise RuntimeError("busy")
            if self.state == "cancelled" and self.filename:
                self.prev_klipper = ("cancelled", self.filename)
            self.state, self.filename, self.progress = "printing", name, 0.0
            self.run_started, self.done_before = time.time(), 0.0
            self.calib_until = self.run_started + self.calib_seconds
            self.calib_reset_done = self.calib_seconds <= 0
            if self.calib_seconds > 0:
                self.speed_mode, self.feed = 0, 100
            self.nozzle[1], self.bed[1] = 220.0, 55.0

    def pause(self):
        with self.lock:
            self.tick()
            if self.state == "printing":
                self.done_before = self.progress
                self.state = "paused"

    def resume(self):
        with self.lock:
            if self.state == "paused":
                self.state, self.run_started = "printing", time.time()

    def preparing(self) -> bool:
        return self.state == "printing" and time.time() < self.calib_until

    def cancel(self):
        with self.lock:
            self.tick()
            if self.state in ("printing", "paused"):
                self.cancelled_in_prep = self.preparing()
                self.state = "cancelled"
                self.history.insert(0, {"filename": self.filename, "status": "cancelled", "start_time": time.time() - 5,
                                        "print_duration": 5.0, "filament_used": 100.0})
                self.nozzle[1] = self.bed[1] = 0.0

    def status(self) -> dict:
        self.tick()
        with self.lock:
            layers = 80
            prep = self.preparing() or (self.state == "cancelled" and self.cancelled_in_prep)
            self._polls += 1
            self._blink = self.flicker and self.preparing() and self._polls % 3 == 0
            klipper_state = "standby" if prep else self.state  # like the K2: Klipper only sees the job after preparation
            klipper_file = "" if prep else self.filename
            if prep and self.prev_klipper:  # the K2 keeps the previous job in print_stats while a new one prepares
                klipper_state, klipper_file = self.prev_klipper
            return {
                "webhooks": {"state": "shutdown" if self.estopped else "ready", "state_message": "Printer is ready"},
                "print_stats": {"filename": klipper_file, "state": klipper_state, "message": "",
                                "print_duration": self.progress * self.print_seconds * 100,
                                "info": {"total_layer": layers if self.filename else None,
                                         "current_layer": int(self.progress * layers) if self.filename else None}},
                "virtual_sdcard": {"progress": self.progress, "is_active": self.state == "printing", "layer": 0, "layer_count": 0},
                "display_status": {"progress": self.progress, "message": None},
                "extruder": {"temperature": self.nozzle[0], "target": self.nozzle[1], "nozzle_diameter": 0.4},
                "heater_bed": {"temperature": self.bed[0], "target": self.bed[1]},
                "temperature_sensor chamber_temp": {"temperature": 30.5},
                "pause_resume": {"is_paused": self.state == "paused"},
                "idle_timeout": {"state": "Printing" if self.state in ("printing", "paused") and not self._blink else "Ready"},
                "filament_switch_sensor filament_sensor": {"filament_detected": self.filament, "enabled": True},
                "output_pin LED": {"value": float(self.light)},
                "toolhead": {"homed_axes": "xyz" if self.state != "standby" else ""},
                "gcode_move": {"speed_factor": self.feed / 100},
            }

    def ws_params(self) -> dict:
        self.tick()
        with self.lock:
            left = int((1 - self.progress) * self.print_seconds * 100) if self.state in ("printing", "paused") else 0
            code = {"standby": 0, "printing": 1, "complete": 2, "cancelled": 4, "paused": 5}.get(self.state, 0)
            if self.flicker and self.preparing() and int(time.time() * 2) % 3 == 0:
                code = 0
            return {"model": "F021", "hostname": "Fake K2 ", "printProgress": int(self.progress * 100),
                    "state": code, "deviceState": 1 if code in (1, 5) else 0, "repoPlrStatus": self.power_loss,
                    "printFileName": ("/mnt/UDISK/printer_data/gcodes/" + self.filename) if self.filename else "",
                    "printLeftTime": left, "lightSw": self.light, "modelFanPct": 100 if self.state == "printing" else 0,
                    "caseFanPct": 0, "auxiliaryFanPct": 0, "speedMode": self.speed_mode,
                    "curFeedratePct": 25 if self.speed_mode == 1 else self.feed, "maxNozzleTemp": 300,
                    "layer": int(self.progress * 80) if self.filename else 0, "TotalLayer": 80 if self.filename else 0,
                    "maxBedTemp": 100, "maxBoxTemp": 60, "modelVersion": "DWIN sw ver:9.9.9.9;", "cfsConnect": 0,
                    "err": {"errcode": 0, "key": 0, "value": ""}}


def make_http_handler(p: FakePrinter):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _err(self, code, msg):
            self._send({"error": {"code": code, "message": msg}}, code)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/printer/info":
                return self._send({"result": {"state": "shutdown" if p.estopped else "ready", "hostname": "fake-k2",
                                              "software_version": "fake", "cpu_info": "test"}})
            if u.path == "/server/info":
                return self._send({"result": {"api_version_string": "1.0.5"}})
            if u.path == "/server/files/list":
                with p.lock:
                    return self._send({"result": [{"path": n, "size": len(b), "modified": p.mtimes[n], "permissions": "rw"}
                                                  for n, b in p.files.items()]})
            if u.path == "/server/files/roots":
                return self._send({"result": [{"name": "gcodes", "path": "/mnt/UDISK/printer_data/gcodes"}]})
            if u.path == "/server/history/list":
                lim = int(q.get("limit", ["10"])[0])
                return self._send({"result": {"count": len(p.history), "jobs": p.history[:lim]}})
            if u.path.startswith("/server/files/logs/"):
                body = ("cut line\n[INFO] 2026-12-10 18:38:55,246 [root] z_align_status noise\n"
                        "[INFO] 2026-12-10 18:46:40,742 [root] [gcode:respond_info:453] CANCEL_PRINT success\n"
                        "[INFO] 2026-12-10 18:46:41,228 [root] Stats 16357.2: gcodein=0 noise\n"
                        "[ERROR] 2026-12-10 18:46:59,520 [root] b'buf_len = 0x0'\n"
                        "[INFO] 2026-12-10 18:47:00,000 [root] action:cancel\n").encode()
                self.send_response(206 if self.headers.get("Range") else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path.startswith("/server/files/gcodes/"):
                name = unquote(u.path[len("/server/files/gcodes/"):])
                if name not in p.files:
                    return self._err(404, "not found")
                body = p.files[name]
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            return self._err(404, f"no route {u.path}")

        def do_DELETE(self):
            u = urlparse(self.path)
            if u.path.startswith("/server/files/gcodes/"):
                name = unquote(u.path[len("/server/files/gcodes/"):])
                with p.lock:
                    if name not in p.files:
                        return self._err(404, "not found")
                    del p.files[name]
                return self._send({"result": {"item": {"path": name}}})
            return self._err(404, "no route")

        def do_POST(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            body = self._body()
            if u.path == "/printer/objects/query":
                if p.malformed:  # a broken firmware answer, to exercise the CLI's error handling
                    return self._send({"result": {"eventtime": 1, "status": ["not", "a", "dict"]}})
                want = json.loads(body or b"{}").get("objects", {})
                st = p.status()
                return self._send({"result": {"eventtime": time.time(), "status": {k: v for k, v in st.items() if k in want}}})
            if u.path == "/server/files/upload":
                ctype = self.headers.get("Content-Type", "")
                m = re.search(r"boundary=(.+)", ctype)
                if not m:
                    return self._err(400, "no boundary")
                boundary = m.group(1).encode()
                name, content = None, None
                for part in body.split(b"--" + boundary):
                    head, _, data = part.partition(b"\r\n\r\n")
                    fm = re.search(rb'name="file"; filename="([^"]+)"', head)
                    if fm:
                        name, content = fm.group(1).decode(), data[:-2] if data.endswith(b"\r\n") else data
                if not name:
                    return self._err(400, "no file part")
                with p.lock:
                    p.files[name] = content
                    p.mtimes[name] = time.time()
                return self._send({"result": {"item": {"path": name, "root": "gcodes"}, "action": "create_file"}}, 201)
            if u.path == "/printer/print/start":
                p.started_via = "moonraker"
                try:
                    p.start(q.get("filename", [""])[0])
                except KeyError:
                    return self._err(400, "file not found")
                except RuntimeError:
                    return self._err(400, "Printer busy")
                return self._send({"result": "ok"})
            if u.path == "/printer/print/pause":
                p.pause()
                return self._send({"result": "ok"})
            if u.path == "/printer/print/resume":
                p.resume()
                return self._send({"result": "ok"})
            if u.path == "/printer/print/cancel":
                p.cancel()
                return self._send({"result": "ok"})
            if u.path == "/printer/gcode/script":
                script = json.loads(body or b"{}").get("script", "")
                with p.lock:
                    p.gcode_log.append(script)
                    for line in script.splitlines():
                        m = re.match(r"M104 S(\d+)", line)
                        if m:
                            p.nozzle[1] = float(m.group(1))
                        m = re.match(r"M140 S(\d+)", line)
                        if m:
                            p.bed[1] = float(m.group(1))
                return self._send({"result": "ok"})
            if u.path == "/printer/emergency_stop":
                p.estopped = True
                return self._send({"result": "ok"})
            if u.path == "/printer/firmware_restart":
                p.estopped = False
                return self._send({"result": "ok"})
            return self._err(404, f"no route {u.path}")
    return H


def _ws_read_frame(conn: socket.socket):
    def exact(n):
        b = b""
        while len(b) < n:
            c = conn.recv(n - len(b))
            if not c:
                raise ConnectionError
            b += c
        return b
    b1, b2 = exact(2)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack(">H", exact(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", exact(8))[0]
    mask = exact(4) if b2 & 0x80 else b"\0\0\0\0"
    data = bytes(x ^ mask[i & 3] for i, x in enumerate(exact(n)))
    return b1 & 0x0F, data


def _ws_send(conn: socket.socket, text: str):
    data = text.encode()
    n = len(data)
    head = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n) if n < 65536
                            else bytes([127]) + struct.pack(">Q", n))
    conn.sendall(head + data)


def ws_client(conn: socket.socket, p: FakePrinter):
    try:
        req = b""
        while b"\r\n\r\n" not in req:
            c = conn.recv(4096)
            if not c:
                return
            req += c
        key = re.search(rb"Sec-WebSocket-Key: *(\S+)", req, re.I).group(1)
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        while True:
            op, data = _ws_read_frame(conn)
            if op == 0x8:
                return
            if op != 0x1:
                continue
            msg = json.loads(data)
            params = msg.get("params", {})
            if msg.get("method") == "get" and "reqGcodeFile" in params:
                with p.lock:
                    lst = [{"name": n, "path": "/mnt/UDISK/printer_data/gcodes/" + n, "file_size": len(b), "timeCost": 1320,
                            "consumables": 2500, "material": "PLA", "nozzleTemp": 22000, "bedTemp": 5500, "modelZ": 4800}
                           for n, b in p.files.items()]
                _ws_send(conn, json.dumps({"retGcodeFileInfo2": lst}))
            elif msg.get("method") == "get":
                full = p.ws_params()
                keys = list(full)
                _ws_send(conn, json.dumps({k: full[k] for k in keys[: len(keys) // 2]}))  # split like the real one
                _ws_send(conn, json.dumps({k: full[k] for k in keys[len(keys) // 2:]}))
            elif msg.get("method") == "set":
                with p.lock:
                    if "lightSw" in params:
                        p.light = int(params["lightSw"])
                    if "speedMode" in params:
                        p.speed_mode = int(params["speedMode"])
                    if "setFeedratePct" in params:
                        p.feed = int(params["setFeedratePct"])
                    if params.get("pause") == 1:
                        p.pause()
                    if params.get("pause") == 0:
                        p.resume()
                    if params.get("stop") == 1:
                        p.cancel()
                    if "opGcodeFile" in params:
                        assert params["opGcodeFile"].startswith("printprt:/mnt/UDISK/printer_data/gcodes/"), params
                        p.start_requests += 1
                        name = params["opGcodeFile"].rsplit("/", 1)[-1]
                        if p.start_delay:  # a printer that takes the job late
                            threading.Timer(p.start_delay, p.start, args=(name,)).start()
                            p.started_via = "ws"
                        elif not p.ignore_start:
                            p.started_via = "ws"
                            p.start(name)
                _ws_send(conn, json.dumps({k: v for k, v in params.items()}))
    except (ConnectionError, OSError, ValueError, AttributeError):
        pass
    finally:
        conn.close()


def serve(printer: FakePrinter | None = None, host: str = "127.0.0.1"):
    """Start both servers in daemon threads. Returns (printer, moonraker_port, ws_port, stop_fn)."""
    printer = printer or FakePrinter()
    httpd = ThreadingHTTPServer((host, 0), make_http_handler(printer))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    ws = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ws.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ws.bind((host, 0))
    ws.listen(16)
    running = [True]

    def accept_loop():
        while running[0]:
            try:
                c, _ = ws.accept()
            except OSError:
                return
            threading.Thread(target=ws_client, args=(c, printer), daemon=True).start()
    threading.Thread(target=accept_loop, daemon=True).start()

    def stop():
        running[0] = False
        httpd.shutdown()
        httpd.server_close()
        ws.close()
    return printer, httpd.server_address[1], ws.getsockname()[1], stop


if __name__ == "__main__":
    pr, mp, wp, _ = serve(FakePrinter(float(sys.argv[1]) if len(sys.argv) > 1 else 60.0))
    print(f"fake K2: CREALITY_HOST=127.0.0.1 CREALITY_MOONRAKER_PORT={mp} CREALITY_WS_PORT={wp}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
