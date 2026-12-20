"""Tests for the creality CLI. Runs against a fake K2 (tests/fake_k2.py), never the real printer.

    python -m unittest discover -s tests -v        (from the skill folder)
"""
from __future__ import annotations

import json
import re
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import creality  # noqa: E402
import fake_k2  # noqa: E402

CLI = os.path.join(ROOT, "creality.py")


def SAFE_ENV(home):
    """Environment for CLI subprocesses that must never reach a real printer."""
    return dict(os.environ, CREALITY_HOME=home, CREALITY_HOST="127.0.0.1", CREALITY_MOONRAKER_PORT="1",
                CREALITY_WS_PORT="1", PYTHONIOENCODING="utf-8")
HAVE_APP = creality.find_creality_print() is not None


def binary_stl(path, tris):
    with open(path, "wb") as f:
        f.write(b"t".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<12fH", 0, 0, 0, *t[0], *t[1], *t[2], 0))


def read_stl_bbox(path):
    with open(path, "rb") as f:
        f.seek(80)
        n = struct.unpack("<I", f.read(4))[0]
        pts = []
        for _ in range(n):
            vals = struct.unpack("<12fH", f.read(50))
            pts += [vals[3:6], vals[6:9], vals[9:12]]
    xs, ys, zs = zip(*pts)
    return n, (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


@unittest.skipUnless(HAVE_APP, "Creality Print is not installed")
class CliAgainstFakePrinter(unittest.TestCase):
    def setUp(self):
        self.printer, mport, wport, self.stop_server = fake_k2.serve(fake_k2.FakePrinter(print_seconds=6.0))
        self.home = tempfile.mkdtemp(prefix="creality_test_home_")
        self.env = dict(os.environ, CREALITY_HOME=self.home, CREALITY_HOST="127.0.0.1",
                        CREALITY_MOONRAKER_PORT=str(mport), CREALITY_WS_PORT=str(wport), NO_COLOR="1",
                        CREALITY_GUARD_OFFLINE_S="5",
                        PYTHONIOENCODING="utf-8")

    def tearDown(self):
        self.stop_server()

    def run_cli(self, *args, timeout=60):
        r = subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, env=self.env,
                           timeout=timeout, stdin=subprocess.DEVNULL, encoding="utf-8")
        return r

    def run_json(self, *args, expect=0, timeout=60):
        r = self.run_cli(*args, "--json", timeout=timeout)
        self.assertEqual(r.returncode, expect, f"{args}: rc={r.returncode}\nstdout={r.stdout}\nstderr={r.stderr}")
        out = r.stdout.strip()
        return json.loads(out) if out.startswith("{") and out.count("\n{") == 0 else out

    def gcode(self, name="part_PLA_10m0s.gcode", model="Creality K2", bbox="100,100,0,160,160,20"):
        path = os.path.join(self.home, name)
        with open(path, "w") as f:
            f.write(f"; HEADER_BLOCK_START\n; total layer number: 100\n; OBJECTS_BOUNDING = {bbox}\n"
                    f"G28\nG1 X10 Y10 E1\n; estimated printing time (normal mode) = 10m 0s\n"
                    f"; total filament used [g] = 4.20\n; printer_model = {model}\n; filament_type = PLA\n")
        return path

    def wait_state(self, want, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if self.printer.state == want:
                return
            time.sleep(0.1)
        self.fail(f"printer never reached {want} (is {self.printer.state})")

    # -------------------------------------------------------------------------------------------
    def test_status(self):
        s = self.run_json("status")
        self.assertTrue(s["ok"])
        self.assertEqual(s["state"], "standby")
        self.assertEqual(s["printer"]["model"], "K2")
        self.assertEqual(s["printer"]["name"], "Fake K2")
        self.assertTrue(s["filament_detected"])
        line = self.run_cli("status", "--line").stdout
        self.assertIn("Idle", line)

    def test_start_needs_yes_then_runs_to_done(self):
        r = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", expect=5)
        self.assertIn("not confirmed", r if isinstance(r, str) else r["error"])
        self.assertEqual(self.printer.state, "standby")
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes")
        self.assertTrue(res["started"])
        self.assertEqual(res["file"], "3DBench_PLA_22m.gcode")
        out = self.run_json("watch", "--until-done", "--interval", "0.5", "--heartbeat", "0", timeout=60)
        lines = [json.loads(ln) for ln in out.splitlines()]
        self.assertTrue(any(ln["line"].startswith("Printing... [") and ln["line"].endswith("% Done]") for ln in lines), lines)
        self.assertEqual(lines[-1]["state"], "complete")
        self.assertEqual(self.printer.state, "complete")

    def test_watch_notifies_on_finish_and_pause(self):
        log = os.path.join(self.home, "notify.log")
        self.env["CREALITY_NOTIFY_LOG"] = log
        self.printer.print_seconds = 6
        self.printer.start("3DBench_PLA_22m.gcode")
        import threading
        threading.Timer(1.5, self.printer.pause).start()
        threading.Timer(7.5, self.printer.resume).start()   # long enough for two paused polls (toast debounce)
        r = self.run_cli("watch", "--until-done", "--notify", "--interval", "0.4", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(log, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Print paused", text)
        self.assertIn("Print finished", text)
        self.assertIn("Print finished", r.stdout + text)

    def test_watch_time_left_counts_down_smoothly(self):
        self.printer.print_seconds = 30  # the fake reports printLeftTime = (1-p) * 30 * 100 s
        self.printer.start("3DBench_PLA_22m.gcode")
        out = self.run_json("watch", "--interval", "0.5", "--heartbeat", "0", "--timeout", "4", timeout=60)
        lefts = [json.loads(ln)["remaining_s"] for ln in out.splitlines()]
        self.assertGreater(len(lefts), 3)
        self.assertTrue(all(x is not None for x in lefts), lefts)
        self.assertTrue(all(b <= a + 1 for a, b in zip(lefts, lefts[1:])), f"time left jumped up: {lefts}")

    def wait_for(self, cond, timeout=30, what="condition"):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return
            time.sleep(0.2)
        self.fail(f"timed out waiting for {what}")

    def test_speed_cached_through_calibration(self):
        self.env["CREALITY_GUARD_INTERVAL"] = "0.5"
        self.printer.calib_seconds, self.printer.print_seconds = 4, 60
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", "--speed", "silent")
        self.assertTrue(res["speed_guard"])
        self.assertEqual(self.printer.speed_mode, 0)          # calibrating at standard speed
        sp = self.run_json("speed")
        self.assertEqual(sp["pending"]["status"], "waiting")
        self.wait_for(lambda: self.printer.speed_mode == 1, 30, "silent mode after calibration")
        pend_file = os.path.join(self.home, "speed_pending.json")
        self.wait_for(lambda: json.load(open(pend_file))["status"] == "applied", 30, "guard to confirm")
        with open(os.path.join(self.home, "speed_guard.log"), encoding="utf-8") as f:
            self.assertIn("set silent", f.read())

    def test_speed_guard_gives_up_when_the_printer_disappears(self):
        self.env["CREALITY_GUARD_INTERVAL"] = "0.5"
        self.printer.calib_seconds, self.printer.print_seconds = 120, 60
        self.assertTrue(self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", "--speed", "silent")["speed_guard"])
        self.stop_server()                                     # printer switched off mid-preparation
        pend_file = os.path.join(self.home, "speed_pending.json")
        self.wait_for(lambda: json.load(open(pend_file))["status"] == "printer_offline", 40, "guard to give up")

    def test_speed_change_during_print_and_during_calibration(self):
        self.env["CREALITY_GUARD_INTERVAL"] = "0.5"
        self.printer.calib_seconds, self.printer.print_seconds = 3, 60
        self.printer.start("3DBench_PLA_22m.gcode")
        res = self.run_json("speed", "ultraschnell")             # still calibrating -> cached
        self.assertEqual(res["status"], "waiting")
        self.wait_for(lambda: self.printer.feed == 125 and self.printer.progress > 0, 30, "ultra after calibration")
        res = self.run_json("speed", "stabil")                   # printing -> immediately
        self.assertTrue(res["ok"])
        self.assertEqual((self.printer.speed_mode, self.printer.feed), (0, 50))
        self.run_json("speed", "500", expect=2)
        self.run_json("speed", "warp", expect=2)

    def test_watch_text_line(self):
        self.printer.start("3DBench_PLA_22m.gcode")
        r = self.run_cli("watch", "--once")
        self.assertRegex(r.stdout, r"Printing\.\.\. \[\d+% Done\]")
        self.assertIn("left", r.stdout)

    def test_pause_resume_stop(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        res = self.run_json("pause")
        self.assertEqual((res["state"], res["via"]), ("paused", "ws"))
        self.assertEqual(self.run_json("resume")["state"], "printing")
        self.run_json("stop", expect=5)
        self.assertEqual(self.printer.state, "printing")
        self.assertEqual(self.run_json("stop", "--yes")["state"], "cancelled")
        self.run_json("pause", expect=5)  # nothing to pause any more

    def test_print_local_gcode_and_refuse_when_busy(self):
        path = self.gcode()
        res = self.run_json("print", "--direct", path, "--yes")
        self.assertTrue(res["started"])
        self.assertIn("part_PLA_10m0s.gcode", self.printer.files)
        self.assertEqual(res["estimate_s"], 600)
        busy = self.run_json("print", "--direct", path, "--yes", expect=5)
        self.assertIn("busy", busy["error"])

    def test_print_dry_run_sends_nothing(self):
        res = self.run_json("print", self.gcode(), "--dry-run")
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["estimate_s"], 600)
        self.assertNotIn("part_PLA_10m0s.gcode", self.printer.files)
        self.assertEqual(self.printer.state, "standby")

    def test_print_refuses_wrong_printer_and_too_big(self):
        res = self.run_json("print", "--direct", self.gcode(model="Creality K2 Plus", bbox="10,10,0,330,330,20"), "--yes", expect=5)
        self.assertIn("K2 Plus", res["error"])
        self.assertIn("bed is 260", res["error"])
        self.assertEqual(self.printer.state, "standby")

    def test_print_refuses_without_filament(self):
        self.printer.filament = False
        res = self.run_json("print", "--direct", self.gcode(), "--yes", expect=5)
        self.assertIn("filament", res["error"])

    def test_send_keeps_both_on_name_clash_then_delete(self):
        path = self.gcode(name="3DBench_PLA_22m.gcode")
        self.run_json("send", "--direct", path, expect=5)            # a direct upload asks first
        res = self.run_json("send", "--direct", path, "--yes")
        self.assertEqual(res["file"], "3DBench_PLA_22m_2.gcode")
        self.assertEqual(self.printer.state, "standby")
        self.run_json("delete", "3DBench_PLA_22m_2", expect=5)
        self.run_json("delete", "3DBench_PLA_22m_2", "--yes")
        self.assertNotIn("3DBench_PLA_22m_2.gcode", self.printer.files)

    def test_files_and_history(self):
        f = self.run_json("files")
        self.assertEqual(f["count"], 2)
        self.assertEqual(f["files"][0]["path"], "3DBench_PLA_22m.gcode")
        self.assertEqual(f["files"][0]["estimate_s"], 1320)  # from the printer's own file info
        self.assertEqual(f["files"][0]["material"], "PLA")
        self.assertEqual(self.run_json("history")["count"], 0)

    def test_names(self):
        res = self.run_json("start", "--direct", "PLA", expect=2)          # interactive-style fuzzy: ambiguous
        self.assertIn("matches 2 files", res["error"])
        res = self.run_json("start", "--direct", "bench", "--yes", expect=2)  # with --yes only exact names
        self.assertIn("3DBench_PLA_22m.gcode", res["hint"])
        self.assertEqual(self.printer.state, "standby")
        local = self.gcode(name="3DBench_PLA_22m.gcode")         # `start` never uploads a local file
        r = subprocess.run([sys.executable, CLI, "start", "--direct", "3DBench_PLA_22m.gcode", "--yes", "--json"], capture_output=True,
                           text=True, env=self.env, cwd=os.path.dirname(local), stdin=subprocess.DEVNULL, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("3DBench_PLA_22m_2.gcode", self.printer.files)

    def test_preparing_phase_counts_as_printing_and_can_be_stopped(self):
        self.printer.calib_seconds, self.printer.print_seconds = 30, 60
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes")
        self.assertTrue(res["started"], res)                 # Klipper still says standby here
        s = self.run_json("status")
        self.assertEqual((s["state"], s["phase"], s["file"]), ("printing", "preparing", "3DBench_PLA_22m.gcode"))
        self.assertIn("Preparing...", self.run_cli("watch", "--once").stdout)
        self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", expect=5)  # busy, no double start
        res = self.run_json("stop", "--yes")
        self.assertEqual(res["state"], "cancelled")
        self.assertEqual(self.printer.state, "cancelled")

    def test_trial_cancels_before_the_first_layer(self):
        self.printer.calib_seconds, self.printer.print_seconds = 30, 60
        self.run_json("trial", "3DBench_PLA_22m.gcode", expect=5)  # moves the printer: needs --yes
        res = self.run_json("trial", "3DBench_PLA_22m.gcode", "--yes", "--hold", "2")
        self.assertTrue(res["accepted"] and res["stopped"], res)
        self.assertFalse(res["reached_first_layer"])
        self.assertIn("preparing", res["phases_seen"])
        self.assertEqual(self.printer.state, "cancelled")
        self.assertEqual(self.printer.progress, 0.0)

    def test_restart_after_cancel_never_double_starts(self):
        """Regression for the 2026-12-10 nozzle crash: start, cancel, start another file. The second start must be
        recognised from the websocket, must not fall back to Moonraker, and must not run twice."""
        self.printer.calib_seconds, self.printer.print_seconds = 40, 60
        self.env["CREALITY_START_COOLDOWN"] = "0"   # the cool-down has its own tests; here: recognition of the 2nd job
        self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes")
        self.run_json("stop", "--yes")
        res = self.run_json("start", "--direct", "old_part_PLA_1h2m3s.gcode", "--yes")
        self.assertTrue(res["started"], res)
        self.assertEqual(res["via"], "ws")
        self.assertEqual(self.printer.started_via, "ws")
        s = self.run_json("status")
        self.assertEqual((s["phase"], s["file"]), ("preparing", "old_part_PLA_1h2m3s.gcode"))

    def test_moonraker_start_refused_on_creality_printers(self):
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", "--via", "moonraker", expect=5)
        self.assertIn("starting through Moonraker is disabled", res["error"])
        self.assertEqual(self.printer.state, "standby")

    def test_raw_gcode_can_never_start_a_print(self):
        for g in ("SDCARD_PRINT_FILE FILENAME=3DBench_PLA_22m.gcode", "M23 3DBench_PLA_22m.gcode", "M24",
                  "START_PRINT EXTRUDER_TEMP=220 BED_TEMP=50"):
            res = self.run_json("gcode", g, "--yes", "--force", expect=5)
            self.assertIn("may not start a print", res["error"])
        self.assertEqual((self.printer.state, self.printer.gcode_log), ("standby", []))

    def test_unconfirmed_start_is_a_failure_and_blocks_a_retry(self):
        self.printer.ignore_start = True
        r = self.run_cli("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", "--json", timeout=120)
        res = json.loads(r.stdout)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertFalse(res["ok"] or res["started"])
        self.assertIn("do NOT send it again", res["warning"])
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", expect=5)   # immediate retry: blocked
        self.assertIn("s ago", res["error"])
        self.assertEqual(self.printer.start_requests, 1)                           # exactly one start went out
        self.env["CREALITY_START_COOLDOWN"] = "0"
        self.printer.ignore_start = False
        self.assertTrue(self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes")["started"])

    def test_no_motion_while_the_printer_prepares_after_a_cancel(self):
        """Klipper still shows the old cancelled job while the K2 prepares a new one: motion must still be refused."""
        self.printer.calib_seconds, self.printer.print_seconds = 60, 60
        self.printer.start("3DBench_PLA_22m.gcode")
        self.printer.cancel()
        self.printer.start("old_part_PLA_1h2m3s.gcode")          # preparing; Klipper says 'cancelled' (old job)
        for args in (("home", "--yes", "--force"), ("gcode", "G28", "--yes", "--force"),
                     ("gcode", "FORCE_MOVE STEPPER=stepper_z DISTANCE=5 VELOCITY=5", "--yes", "--force"),
                     ("restart", "--yes"), ("temp", "--bed", "60", "--yes"), ("cool",)):
            res = self.run_json(*args, expect=5)
            self.assertIn("busy", res["error"], args)
        self.assertEqual(self.printer.gcode_log, [])

    def test_status_reports_busy_and_lock(self):
        s = self.run_json("status")
        self.assertEqual((s["busy"], s["start_locked"]), (False, False))
        self.printer.calib_seconds, self.printer.print_seconds = 60, 60
        self.printer.start("3DBench_PLA_22m.gcode")
        with open(os.path.join(self.home, "START_LOCKED.txt"), "w") as f:
            f.write("test lock")
        s = self.run_json("status")
        self.assertEqual((s["busy"], s["start_locked"]), (True, True))

    def test_internal_errors_still_answer_json(self):
        self.printer.malformed = True
        r = self.run_cli("status", "--json")
        res = json.loads(r.stdout)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(res["ok"])
        self.assertIn("internal error", res["error"])

    def test_odd_file_names_upload_and_start(self):
        path = self.gcode(name="Halterung für Dose #2 (v3)_PLA_10m0s.gcode")
        res = self.run_json("print", "--direct", path, "--yes", "--name", 'Halterung für "Dose" #2: v3?.gcode')
        self.assertTrue(res["started"], res)
        self.assertEqual(res["file"], "Halterung für Dose #2 v3.gcode")
        self.assertIn("Halterung für Dose #2 v3.gcode", self.printer.files)
        self.assertEqual(self.run_json("status")["file"], "Halterung für Dose #2 v3.gcode")
        self.assertEqual(creality.printer_file_name("a/b\\c:d*e?f.gcode"), "cdef.gcode")

    def test_start_lock(self):
        with open(os.path.join(self.home, "START_LOCKED.txt"), "w") as f:
            f.write("test lock")
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", expect=5)
        self.assertIn("LOCKED", res["error"])
        self.run_json("print", self.gcode(), "--dry-run")            # dry runs stay allowed
        self.run_json("unlock-starts", expect=5)                     # not from a script
        self.assertEqual(self.printer.state, "standby")

    def test_start_refused_while_printer_busy(self):
        self.printer.calib_seconds, self.printer.print_seconds = 40, 60
        self.printer.start("3DBench_PLA_22m.gcode")
        self.run_json("start", "--direct", "old_part_PLA_1h2m3s.gcode", "--yes", expect=5)

    def test_dry_run_while_busy_reports_instead_of_refusing(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        res = self.run_json("print", self.gcode(), "--dry-run")
        self.assertTrue(res["dry_run"])
        self.assertTrue(any("busy" in w for w in res["warnings"]), res["warnings"])

    def test_trial_cancels_a_late_starting_job(self):
        self.printer.calib_seconds, self.printer.print_seconds = 120, 60
        self.printer.start_delay = 33          # accepted only after the 30 s start check
        r = self.run_cli("trial", "3DBench_PLA_22m.gcode", "--yes", "--json", timeout=180)
        res = json.loads(r.stdout)
        self.assertTrue(res["stopped"], res)
        self.assertEqual(self.printer.state, "cancelled")

    def test_default_print_hands_off_to_creality_print(self):
        log = os.path.join(self.home, "handoff.log")
        self.env["CREALITY_HANDOFF_LOG"] = log
        path = self.gcode()
        res = self.run_json("print", path, "--yes")
        self.assertTrue(res["handoff"])
        self.assertIn("press Print", res["next"])
        with open(log, encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), os.path.abspath(path))
        self.assertEqual((self.printer.state, self.printer.start_requests), ("standby", 0))
        self.assertNotIn("part_PLA_10m0s.gcode", self.printer.files)     # nothing uploaded by the CLI
        res = self.run_json("send", path)                                  # send hands off too
        self.assertTrue(res["handoff"])
        res = self.run_json("start", "3DBench_PLA_22m.gcode", "--yes", expect=2)
        self.assertIn("printer's screen", res["error"])

    def test_handoff_works_while_printer_is_locked_or_busy(self):
        self.env["CREALITY_HANDOFF_LOG"] = os.path.join(self.home, "handoff.log")
        with open(os.path.join(self.home, "START_LOCKED.txt"), "w") as f:
            f.write("test lock")
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        res = self.run_json("print", self.gcode())
        self.assertTrue(res["handoff"])
        self.assertTrue(any("busy" in w for w in res["warnings"]))
        self.run_json("print", "--direct", self.gcode(), "--yes", expect=5)   # the CLI's own start stays locked

    def test_websocket_failure_during_start_never_falls_back(self):
        """Second-review hazard 1: the websocket dies at the moment of sending -> no Moonraker start, ever."""
        self.printer.calib_seconds = 30
        wrapper = os.path.join(self.home, "cut_ws.py")
        with open(wrapper, "w", encoding="utf-8") as f:
            code = ["import sys", "sys.path.insert(0, %r)" % ROOT, "import creality as C", "orig = C.CrealityWS.set",
                    "def broken(ws, params, settle=0.6):", "    if 'opGcodeFile' in params:",
                    "        raise ConnectionError('websocket dropped')", "    return orig(ws, params, settle)",
                    "C.CrealityWS.set = broken", "sys.exit(C.main(sys.argv[1:]))"]
            f.write(chr(10).join(code) + chr(10))
        r = subprocess.run([sys.executable, wrapper, "start", "--direct", "3DBench_PLA_22m.gcode", "--yes", "--json"],
                           capture_output=True, text=True, env=self.env, timeout=120, stdin=subprocess.DEVNULL,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertEqual((self.printer.state, self.printer.started_via), ("standby", None))

    def test_power_loss_resume_is_treated_as_a_start(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        self.printer.pause()
        self.printer.power_loss = 1
        res = self.run_json("resume", "--yes", expect=5)
        self.assertIn("power loss", res["error"])
        self.assertEqual(self.printer.state, "paused")

    def test_busy_gcode_allow_list(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        for g in ("G28XY", "M600", "PAUSE", "TEST_RESONANCES AXIS=X", "SAVE_CONFIG", "MY_MACRO"):
            self.run_json("gcode", g, "--yes", "--force", expect=5)
        self.run_json("gcode", "M104 S215", "--yes", "--force")                # heaters only, with --force
        self.assertEqual(self.printer.gcode_log, ["M104 S215"])

    def test_logs_filtered_and_grep(self):
        res = self.run_json("logs")
        text = "\n".join(res["lines"])
        self.assertIn("CANCEL_PRINT success", text)
        self.assertNotIn("z_align_status", text)     # sensor chatter filtered
        self.assertNotIn("cut line", text)           # first (possibly cut) line dropped
        self.assertEqual(len(self.run_json("logs", "--grep", "cancel")["lines"]), 2)
        self.assertIn("z_align_status", "\n".join(self.run_json("logs", "--raw")["lines"]))

    def test_pause_never_falls_back_to_moonraker(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        self.env["CREALITY_WS_PORT"] = "1"                       # websocket unreachable
        res = self.run_json("pause", expect=4)
        self.assertIn("not falling back to Moonraker", res["error"])
        self.assertEqual(self.printer.state, "printing")

    def test_power_loss_flag_as_text_is_still_caught(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        self.printer.pause()
        self.printer.power_loss = "1"
        self.run_json("resume", "--yes", expect=5)
        self.assertEqual(self.printer.state, "paused")

    def test_direct_upload_needs_unlock_and_no_abbreviations(self):
        with open(os.path.join(self.home, "START_LOCKED.txt"), "w") as f:
            f.write("test lock")
        res = self.run_json("send", "--direct", self.gcode(), "--yes", expect=5)
        self.assertIn("LOCKED", res["error"])
        r = self.run_cli("send", "--dir", self.gcode(), "--json")
        self.assertEqual(r.returncode, 2)                          # --dir is not accepted as --direct
        self.assertNotIn("part_PLA_10m0s.gcode", self.printer.files)

    def test_corrupt_start_stamp_counts_as_recent(self):
        with open(os.path.join(self.home, "last_start.json"), "w") as f:
            f.write("{broken")
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", expect=5)
        self.assertIn("s ago", res["error"])
        self.assertEqual(self.printer.start_requests, 0)

    def test_global_options_before_the_command(self):
        r = self.run_cli("--json", "status")
        self.assertTrue(json.loads(r.stdout)["ok"])
        r = self.run_cli("--yes", "light", "on")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.printer.light, 1)

    def test_send_and_start_refuse_misfits(self):
        big = self.gcode(name="big_PLA_10m0s.gcode", model="Creality K2 Plus", bbox="10,10,0,330,330,20")
        res = self.run_json("send", "--direct", big, expect=5)
        self.assertIn("refusing to send", res["error"])
        self.run_json("send", "--direct", big, "--force", "--yes")
        res = self.run_json("start", "--direct", "big_PLA_10m0s.gcode", "--yes", expect=5)
        self.assertIn("bed is 260", res["error"])
        self.assertEqual(self.printer.state, "standby")

    def test_gcode_gate_is_not_fooled(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        for g in ("SET_HEATER_TEMPERATURE HEATER=extruder TARGET=280", "G1X5Y5", "M104S250", "SDCARD_PRINT_FILE FILENAME=x"):
            self.run_json("gcode", g, expect=5)
            self.run_json("gcode", g, "--yes", expect=5)          # during a print even --yes needs --force
        self.run_json("gcode", "M117 still fine")
        self.assertEqual(self.printer.gcode_log, ["M117 still fine"])

    def test_watch_survives_idle_looking_polls_during_preparation(self):
        self.printer.flicker = True
        self.printer.calib_seconds, self.printer.print_seconds = 10, 4
        self.printer.start("3DBench_PLA_22m.gcode")
        r = self.run_cli("watch", "--until-done", "--interval", "0.5", "--heartbeat", "0", "--json", timeout=120)
        lines = [json.loads(ln) for ln in r.stdout.splitlines()]
        self.assertEqual(r.returncode, 0, r.stdout[-800:])
        self.assertFalse([ln for ln in lines if ln["state"] == "standby"], "an idle-looking poll leaked out")
        self.assertTrue(any(ln.get("phase") == "preparing" for ln in lines))
        self.assertEqual(lines[-1], {**lines[-1], "state": "complete", "final": True})

    def test_watch_reports_cancel_during_preparation(self):
        self.printer.calib_seconds, self.printer.print_seconds = 60, 60
        self.printer.start("3DBench_PLA_22m.gcode")
        import threading
        threading.Timer(2.0, self.printer.cancel).start()
        r = self.run_cli("watch", "--until-done", "--interval", "0.5", "--json", timeout=120)
        self.assertEqual(r.returncode, 6, r.stdout[-800:])
        self.assertEqual(json.loads(r.stdout.splitlines()[-1])["state"], "cancelled")

    def test_watch_timeout_while_printing_is_not_done(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        r = self.run_cli("watch", "--until-done", "--timeout", "2", "--interval", "0.5", "--json")
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)

    def test_light_temp_gcode_gates(self):
        self.run_json("light", "on")
        self.assertEqual(self.printer.light, 1)
        self.run_json("light", "toggle")
        self.assertEqual(self.printer.light, 0)
        self.run_json("temp", "--nozzle", "400", "--yes", expect=2)
        self.run_json("temp", "--bed", "60", expect=5)
        self.run_json("temp", "--bed", "60", "--yes")
        self.assertEqual(self.printer.bed[1], 60)
        self.run_json("gcode", "G28", expect=5)
        self.run_json("gcode", "M117 hello")
        self.assertIn("M117 hello", self.printer.gcode_log)
        self.run_json("cool")
        self.assertEqual(self.printer.bed[1], 0)

    def test_cool_refused_during_print(self):
        self.printer.print_seconds = 60
        self.printer.start("3DBench_PLA_22m.gcode")
        self.run_json("cool", expect=5)
        self.assertEqual(self.printer.nozzle[1], 220)

    def test_estop_and_restart(self):
        self.run_json("estop", "--yes")
        self.assertTrue(self.printer.estopped)
        s = self.run_json("status")
        self.assertEqual(s["state"], "klipper-shutdown")
        self.run_json("restart", "--yes")
        self.assertFalse(self.printer.estopped)

    def test_start_routes(self):
        res = self.run_json("start", "--direct", "3DBench_PLA_22m.gcode", "--yes")
        self.assertTrue(res["started"])
        self.assertEqual((res["via"], self.printer.started_via), ("ws", "ws"))  # Creality Print's own route
        self.run_json("stop", "--yes")

    def test_no_start_without_websocket(self):
        self.env["CREALITY_WS_PORT"] = "1"
        r = self.run_cli("start", "--direct", "3DBench_PLA_22m.gcode", "--yes", "--json")  # can't verify -> don't start
        self.assertIn(r.returncode, (4, 5), r.stdout)              # offline, or the real lock (fake not provable)
        self.assertEqual(self.printer.state, "standby")

    def test_download(self):
        dest = os.path.join(self.home, "dl.gcode")
        self.run_json("download", "3DBench_PLA_22m.gcode", dest)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"; benchy\n")

    def test_offline_exit_code(self):
        self.env["CREALITY_MOONRAKER_PORT"] = "1"
        res = self.run_json("status", expect=4)
        self.assertFalse(res["ok"])


@unittest.skipUnless(HAVE_APP, "Creality Print is not installed")
class Slicing(unittest.TestCase):
    def test_slice_cube(self):
        tmp = tempfile.mkdtemp()
        cube = os.path.join(tmp, "cube.stl")
        creality.write_cube_stl(cube, 20)
        r = creality.Slicer(creality.find_creality_print()).slice([cube], tmp, model="K2")
        p = r["plates"][0]
        self.assertTrue(os.path.isfile(p["path"]))
        self.assertGreater(p["time_s"], 60)
        self.assertEqual(p["printer_model"], "Creality K2")
        bb = p["bbox"]
        self.assertAlmostEqual(bb[3] - bb[0], 20, delta=0.5)

    def test_copies_and_scale(self):
        tmp = tempfile.mkdtemp()
        cube = os.path.join(tmp, "cube.stl")
        creality.write_cube_stl(cube, 10)
        r = creality.Slicer(creality.find_creality_print()).slice([cube], tmp, model="K2", copies=3, scale=150)
        bb = r["plates"][0]["bbox"]
        self.assertAlmostEqual(bb[5], 15.0, delta=0.3)          # 150 % of 10 mm
        self.assertGreater((bb[3] - bb[0]) * (bb[4] - bb[1]), 3 * 15 * 15)  # three copies side by side

    def test_slice_reports_support_suggestion(self):
        tmp = tempfile.mkdtemp()
        cube = os.path.join(tmp, "cube.stl")
        creality.write_cube_stl(cube, 20)
        r = subprocess.run([sys.executable, CLI, "slice", cube, "--out", tmp, "--json"], capture_output=True, text=True, env=SAFE_ENV(tmp),
                           encoding="utf-8", stdin=subprocess.DEVNULL)
        d = json.loads(r.stdout)
        self.assertFalse(d["support_suggestion"]["needs_supports"])
        r = subprocess.run([sys.executable, CLI, "supports", cube, "--json"], capture_output=True, text=True, env=SAFE_ENV(tmp),
                           encoding="utf-8", stdin=subprocess.DEVNULL)
        self.assertEqual(json.loads(r.stdout)["summary"], "No supports needed")

    def test_copies_and_scale_survive_the_3mf_retry(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "two.3mf")
        make_3mf(path)
        r = creality.Slicer(creality.find_creality_print()).slice([path], tmp, model="K2", copies=2, scale=200)
        bb = r["plates"][0]["bbox"]
        self.assertAlmostEqual(bb[5], 20.0, delta=0.3)           # 10 mm cubes at 200 %
        self.assertGreaterEqual(max(bb[3] - bb[0], bb[4] - bb[1]), 80 - 0.5)   # the pair is 80 mm wide at 200 %
        self.assertGreater((bb[3] - bb[0]) * (bb[4] - bb[1]), 2 * 80 * 20)   # and there are two of them

    def test_config_writes_dont_collide(self):
        import threading
        home = tempfile.mkdtemp()
        old = creality.CONFIG_DIR, creality.CONFIG_FILE
        creality.CONFIG_DIR, creality.CONFIG_FILE = home, os.path.join(home, "config.json")
        try:
            errs = []

            def w(i):
                try:
                    for _ in range(20):
                        creality.save_config({"default": f"10.0.0.{i}"})
                except Exception as e:  # noqa: BLE001
                    errs.append(e)
            ts = [threading.Thread(target=w, args=(i,)) for i in range(6)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertEqual(errs, [])
            self.assertIn("default", creality.load_config())
            self.assertEqual([f for f in os.listdir(home) if f.endswith(".tmp")], [])
        finally:
            creality.CONFIG_DIR, creality.CONFIG_FILE = old

    def test_thumbnails_embedded(self):
        tmp = tempfile.mkdtemp()
        cube = os.path.join(tmp, "cube.stl")
        creality.write_cube_stl(cube, 20)
        r = creality.Slicer(creality.find_creality_print()).slice([cube], tmp, model="K2")
        th = creality.gcode_thumbnails(r["plates"][0]["path"])
        self.assertEqual(sorted(th), [(96, 96), (300, 300)])
        for data in th.values():
            self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertEqual(creality.gcode_stats(r["plates"][0]["path"])["printer_model"], "Creality K2")

    def test_foreign_project_3mf_falls_back_to_geometry(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "foreign.3mf")
        make_3mf(path)
        with zipfile.ZipFile(path, "a") as z:   # looks like a project from another, newer slicer
            z.writestr("Metadata/project_settings.config", '{"version": "99.9.9.9", "enable_arc_fitting": "1"}')
            z.writestr("Metadata/model_settings.config", "<config><object id=\"1\"><metadata key=\"extruder\" value=\"9\"/></object></config>")
            z.writestr("Metadata/slice_info.config", '<config><header><header_item key="X-BBL-Client-Version" value="99.9.9.9"/></header></config>')
        self.assertTrue(creality.threemf_is_project(path))
        r = creality.Slicer(creality.find_creality_print()).slice([path], tmp, model="K2")
        self.assertTrue(r["plates"])
        self.assertEqual(r["plates"][0]["printer_model"], "Creality K2")

    @unittest.skipUnless(__import__("importlib").util.find_spec("OCP"), "OpenCascade (OCP) not installed")
    def test_step_is_converted(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
        tmp = tempfile.mkdtemp()
        step = os.path.join(tmp, "box.step")
        w = STEPControl_Writer()
        w.Transfer(BRepPrimAPI_MakeBox(20.0, 15.0, 10.0).Shape(), STEPControl_AsIs)
        w.Write(step)
        r = creality.Slicer(creality.find_creality_print()).slice([step], tmp, model="K2")
        bb = r["plates"][0]["bbox"]
        self.assertAlmostEqual(bb[5], 10.0, delta=0.3)
        self.assertEqual(r["converted"], ["box.step"])

    def test_slice_plain_3mf(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "two.3mf")
        make_3mf(path)
        r = creality.Slicer(creality.find_creality_print()).slice([path], tmp, model="K2")
        self.assertEqual(r["converted_3mf"], ["two.3mf"])
        self.assertTrue(r["plates"][0]["name"].startswith("two_"))


def make_3mf(path):
    """Two 10 mm cubes: one plain build item at x=0, one via a component with a +30 mm x transform."""
    v = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    verts = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in v)
    tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f)
    model = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<resources><object id="1" type="model"><mesh><vertices>{verts}</vertices><triangles>{tris}</triangles></mesh></object>'
             '<object id="2" type="model"><components><component objectid="1" transform="1 0 0 0 1 0 0 0 1 30 0 0"/></components></object>'
             '</resources><build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 100 100 0"/>'
             '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 100 100 0"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/3dmodel.model" Id="rel0"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)


class CommandLine(unittest.TestCase):
    """Every command parses, has working --help, and fails with JSON (not a traceback) when the printer is gone."""

    def run_cli(self, *args, timeout=60):
        env = SAFE_ENV(tempfile.mkdtemp())
        return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, env=env, timeout=timeout,
                              stdin=subprocess.DEVNULL, encoding="utf-8")

    def test_help_everywhere(self):
        r = self.run_cli("--help")
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        cmds = sorted(set(re.findall(r"^    ([a-z][a-z-]+)", r.stdout, re.M)))
        self.assertIn("watch", cmds)
        for c in cmds:
            rr = self.run_cli(c, "--help")
            self.assertEqual(rr.returncode, 0, f"{c}: {rr.stderr[-300:]}")
        self.assertIn("[42% Done]", self.run_cli("watch", "--help").stdout)

    def test_real_lock_cannot_be_dodged_with_creality_home(self):
        fake_profile = tempfile.mkdtemp()
        os.makedirs(os.path.join(fake_profile, ".creality"))
        with open(os.path.join(fake_profile, ".creality", "START_LOCKED.txt"), "w") as f:
            f.write("owner lock")
        env = dict(SAFE_ENV(tempfile.mkdtemp()), USERPROFILE=fake_profile, HOME=fake_profile,
                   CREALITY_HOST="10.255.255.1")          # a "real" (non-local) printer address
        r = subprocess.run([sys.executable, CLI, "start", "--direct", "x.gcode", "--yes", "--json"], capture_output=True,
                           text=True, env=env, timeout=60, stdin=subprocess.DEVNULL, encoding="utf-8")
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("LOCKED", json.loads(r.stdout)["error"])

    def test_offline_answers_are_json_and_fast(self):
        for c in (["status"], ["watch", "--once"], ["files"], ["stop", "--yes"], ["home", "--yes"], ["light", "on"]):
            t = time.time()
            r = self.run_cli(*c, "--json")
            self.assertLess(time.time() - t, 30, c)
            res = json.loads(r.stdout)
            self.assertFalse(res["ok"], c)
            self.assertNotEqual(r.returncode, 0, c)


class Units(unittest.TestCase):
    def test_parse_dur(self):
        self.assertEqual(creality.parse_dur("16m 8s"), 968)
        self.assertEqual(creality.parse_dur("4h8m32s"), 4 * 3600 + 8 * 60 + 32)
        self.assertEqual(creality.parse_dur("1d 2h"), 93600)
        self.assertIsNone(creality.parse_dur(""))

    def test_fmt(self):
        self.assertEqual(creality.fmt_dur(3725), "1h 02m")
        self.assertEqual(creality.fmt_dur(545), "9m 05s")
        self.assertEqual(creality.fmt_compact_dur(968), "16m8s")
        self.assertEqual(creality.time_from_name("x.stl_PLA_1h2m3s.gcode"), 3723)
        self.assertIsNone(creality.time_from_name("plain.gcode"))

    def test_3mf_to_stl_keeps_layout(self):
        tmp = tempfile.mkdtemp()
        path, out = os.path.join(tmp, "a.3mf"), os.path.join(tmp, "a.stl")
        make_3mf(path)
        self.assertFalse(creality.threemf_is_project(path))
        n = creality.threemf_to_stl(path, out)
        self.assertEqual(n, 24)
        count, bb = read_stl_bbox(out)
        self.assertEqual(count, 24)
        self.assertEqual(bb, (100, 100, 0, 140, 110, 10))

    def test_render_fallback_png(self):
        tris = [((0, 0, 0), (10, 0, 0), (0, 10, 0)), ((0, 0, 0), (0, 10, 0), (0, 0, 10))]
        import builtins
        real_import = builtins.__import__

        def no_pil(name, *a, **k):
            if name.startswith("PIL"):
                raise ImportError
            return real_import(name, *a, **k)
        builtins.__import__ = no_pil
        try:
            png = creality.render_thumbnail(tris, 32)
        finally:
            builtins.__import__ = real_import
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(b"IEND", png[-12:])

    def test_ws_frame_parser(self):
        ws = creality.CrealityWS("x")
        payload = json.dumps({"a": 1}).encode()
        frame = bytes([0x81, len(payload)]) + payload
        ws.buf = frame[:3]
        self.assertIsNone(ws._parse_frame())  # incomplete frames stay buffered
        ws.buf = frame + frame[:1]
        fin, op, data = ws._parse_frame()
        self.assertEqual((fin, op, data), (0x80, 1, payload))
        self.assertEqual(ws.buf, frame[:1])

    @unittest.skipUnless(__import__("importlib").util.find_spec("trimesh"), "trimesh not installed")
    def test_support_analysis(self):
        import supports as S
        import trimesh

        def tris(m):
            return [tuple(tuple(map(float, v)) for v in f) for f in m.triangles]
        post = trimesh.creation.box((10, 10, 20)); post.apply_translation((15, 15, 10))
        top = trimesh.creation.box((30, 30, 4)); top.apply_translation((15, 15, 22))
        table = S.analyze(tris(trimesh.boolean.union([post, top])))
        self.assertTrue(table["needs_supports"])
        self.assertEqual([r["kind"] for r in table["regions"]], ["overhang"])
        self.assertEqual(table["regions"][0]["center"][2], 20.0)
        w1 = trimesh.creation.box((5, 20, 10)); w1.apply_translation((2.5, 10, 5))
        w2 = trimesh.creation.box((5, 20, 10)); w2.apply_translation((22.5, 10, 5))
        deck = trimesh.creation.box((25, 20, 2)); deck.apply_translation((12.5, 10, 11))
        bridge = S.analyze(tris(trimesh.boolean.union([w1, w2, deck])))
        self.assertFalse(bridge["needs_supports"])
        self.assertEqual([r["kind"] for r in bridge["regions"]], ["bridge"])
        cube = S.analyze(tris(trimesh.creation.box((10, 10, 10))))
        self.assertFalse(cube["needs_supports"])
        self.assertEqual(cube["regions"], [])
        floating = trimesh.creation.box((10, 10, 10)); floating.apply_translation((0, 0, 30))
        pyramid = trimesh.creation.cone(5, 10, sections=4); pyramid.apply_translation((30, 0, 0))
        f = S.analyze(tris(trimesh.util.concatenate([trimesh.creation.box((5, 5, 5)), floating])))
        self.assertTrue(f["needs_supports"])
        self.assertTrue(any(r["height_above_bed"] > 20 for r in f["regions"]))
        png = S.render(tris(trimesh.boolean.union([post, top])), table, 120)
        self.assertTrue(png.startswith(b"\x89PNG"))

    @unittest.skipUnless(__import__("importlib").util.find_spec("trimesh"), "trimesh not installed")
    def test_support_angle_threshold(self):
        import math
        import supports as S
        import trimesh
        for slope, want in ((45, False), (20, True)):
            h = 10 * math.tan(math.radians(slope))
            wall = trimesh.creation.box((5, 20, 30)); wall.apply_translation((2.5, 10, 15))
            ledge = trimesh.convex.convex_hull([(5, 0, 20), (15, 0, 20 + h), (15, 0, 25 + h), (5, 0, 25),
                                                (5, 20, 20), (15, 20, 20 + h), (15, 20, 25 + h), (5, 20, 25)])
            m = trimesh.boolean.union([wall, ledge])
            r = S.analyze([tuple(tuple(map(float, v)) for v in f) for f in m.triangles])
            self.assertEqual(r["needs_supports"], want, (slope, r["regions"]))

    def test_support_analysis_survives_bad_meshes(self):
        import random
        import supports as S
        random.seed(7)
        tris = [((0, 0, 5), (10, 0, 5), (0, 10, 5)), ((0, 0, 5), (0, 10, 5), (10, 0, 5)), ((1, 1, 5), (1.0004, 1, 5), (1, 2, 5)),
                ((0, 0, 0), (0, 0, 0), (0, 0, 0)), ((5, 5, 9), (5.0001, 5.0001, 9), (6, 5, 9))]
        tris += [tuple(tuple(random.uniform(0, 50) for _ in range(3)) for _ in range(3)) for _ in range(300)]
        self.assertIn("summary", S.analyze(tris))
        self.assertEqual(S.analyze([])["summary"], "empty model")

    def test_parse_speed(self):
        self.assertEqual(creality.parse_speed("Still"), {"name": "silent", "pct": 25, "silent": True})
        self.assertEqual(creality.parse_speed("stabil")["pct"], 50)
        self.assertEqual(creality.parse_speed("125%")["name"], "ultra")
        self.assertEqual(creality.parse_speed("80")["name"], "80%")
        self.assertEqual(creality.read_speed({"speedMode": 1, "curFeedratePct": 100})["name"], "silent")
        self.assertEqual(creality.read_speed({"speedMode": 0, "curFeedratePct": 50})["label"], "Stable 50% (Stabil)")
        self.assertTrue(creality.speed_matches({"silent": False, "pct": 125}, creality.parse_speed("ultra")))
        self.assertFalse(creality.speed_matches({"silent": False, "pct": 100}, creality.parse_speed("silent")))
        self.assertFalse(creality.in_print_phase({"state": "printing", "layer": 0, "progress": 0.2}))
        self.assertTrue(creality.in_print_phase({"state": "printing", "layer": 1, "progress": 0.2}))

    def test_status_line(self):
        st = creality.Style(False, True, 4)
        s = {"state": "printing", "progress": 42.4, "layer": 37, "layers": 80, "remaining_s": 540, "eta": "17:42",
             "temps": {"nozzle": [220.1, 220], "bed": [50, 50], "chamber": [30, 0]}}
        line = creality.status_line(st, s)
        self.assertTrue(line.startswith("Printing... [42% Done]"), line)
        self.assertIn("layer 37/80", line)
        self.assertIn("9m 00s left (17:42)", line)

    def test_logo_plain_and_ascii(self):
        st = creality.Style(False, True, 4)
        art = creality.logo(st)
        self.assertIn(".#@@%%%%%%%:+@@%%%%%%@@", art)
        self.assertNotIn("\x1b", art)
        self.assertEqual(creality.logo_compact(creality.Style(False, False, 4)).encode("ascii", "strict").count(b"\n"), 6)

    def test_dash_frame(self):
        import dash
        from collections import deque
        st = creality.Style(False, True, 4)
        s = {"printer": {"name": "K", "model": "K2", "host": "h"}, "state": "printing", "progress": 50.0, "file": "f.gcode",
             "layer": 1, "layers": 2, "elapsed_s": 60, "remaining_s": 60, "eta": "12:00",
             "temps": {"nozzle": [200.0, 220.0], "bed": [50.0, 50.0], "chamber": [None, None]}, "fans": {}, "light": None,
             "speed_pct": None, "filament_detected": None, "error": None}
        hist = {"nozzle": deque([20.0, 100.0, 200.0]), "bed": deque([50.0]), "chamber": deque()}
        lines = dash.render(st, s, None, hist, "", 60, 40, 0)
        text = "\n".join(lines)
        self.assertIn("Printing... [50% Done]", text)
        self.assertIn("left 1m 00s", text)
        self.assertNotIn("Chamber", text)
        self.assertEqual(dash.spark([0, 50, 100], 100, 10), "▁▅█")
        self.assertEqual(dash.spark([25, 25], 250, 10), "▂▂")  # idle temps stay low on the 250 °C scale
        self.assertIn("connecting", "\n".join(dash.render(st, None, None, hist, "", 60, 40, 0)))

    def test_gcode_fits(self):
        ctx = None
        self.assertEqual(creality.check_gcode_fits(ctx, {"printer_model": "Creality K2", "bbox": [1, 1, 0, 259, 259, 250]}, "K2"), [])
        probs = creality.check_gcode_fits(ctx, {"printer_model": "Creality K2 Plus", "bbox": [1, 1, 0, 340, 10, 10]}, "K2")
        self.assertEqual(len(probs), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
