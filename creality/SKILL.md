---
name: creality
description: Prepare and watch prints for the user's Creality K2 3D printer (and other Creality K-series / Klipper printers) through the bundled `creality` CLI. Slice STL/3MF/OBJ/STEP with Creality Print's own engine and stock K2 profiles, check fit and where a model needs supports, hand the finished G-code to the Creality Print app (the user presses Print there), then follow progress as "Printing... [42% Done]", pause / resume / stop, set speed modes (silent / stable 50 / standard 100 / ultra 125), read temperatures, files, history and the printer's logs, set light and fans. Requires Creality Print to be installed (prompts for the download if it is missing). Use whenever the user invokes /creality or asks to "print this", "slice this for the K2", "does this need supports", "how far is my print", "is the printer done", "pause / stop the print", "print it silent", "what's on the printer", "turn the printer light on".
---

# /creality: the K2 from the command line

One stdlib-only Python file does everything. **Every task below is one command: never write your own scripts or polling loops around it.**

```bash
python "$HOME/.claude/skills/creality/creality.py" <command> [options] --json
```

(PowerShell: `python "$env:USERPROFILE\.claude\skills\creality\creality.py" ...`; `creality.cmd` in the same folder is a launcher.)
Always pass `--json` when you, the agent, read the output. Global options (`--json`, `--printer`, `--yes`) work before or after the command.

## Step 0: is Creality Print installed?

Run `doctor --json` once per session. The CLI uses Creality Print's slicer engine, its printer profiles, and the app itself for sending and starting, so it is a hard requirement:

- Exit code **3** / `checks[0].ok == false` → Creality Print is missing. **Tell the user and prompt for the download**: "Creality Print isn't installed; it's needed for slicing, the K2 profiles and for starting prints. Download: https://www.creality.com/pages/download-software. Want me to open the page?" On yes, run `install` (opens the browser). Do nothing else printer-related until it is installed.
- Exit **4** → printer not found: `detect --json`, then `detect --scan --json`. Ask the user to switch it on / join the same network if nothing turns up.

## How printing works: Creality Print sends and starts, the CLI prepares and watches

**The CLI never sends or starts a print by itself.** `print` (and `send`) slice and check the job, then **open the G-code in the Creality Print app**. The user checks the preview there, presses **Print** (or Send) and picks the printer: Creality's own, tested path. Afterwards the CLI follows the job (`watch`, `status`), and `pause` / `resume` / `stop` send exactly the commands Creality Print itself sends.

(`--direct` makes the CLI upload/start on its own. It is **locked** since the 2026-12-10 nozzle crash, see `INCIDENT-2026-12-10.md`; the lock files are `START_LOCKED.txt` in this folder and in `~/.creality`. Only the owner can lift the lock, by typing UNLOCK in `creality unlock-starts` at a terminal. Never delete, move or work around it.)

## Safety rules (physical machine: read before every action)

1. **Always fine**: `status`, `watch`, `files`, `history`, `info`, `logs`, `profiles`, `slice`, `supports`, `doctor`, `detect`, `download`, `print --dry-run`, and `print` / `send` (they only open the file in Creality Print).
2. **Printing is the user's click in Creality Print.** When you hand a job over, tell them: file, time and grams, the support verdict, and that **the bed must be clear**.
3. **stop / estop / delete / home / heat / restart** only when the user asked for exactly that. `stop` can't be undone: say which print and how far it is before you run it.
4. Never `--force` past a refusal (busy printer, no filament, model too big, wrong printer model) without telling the user what the refusal said and getting a yes.
5. Without `--yes`, every moving/heating/deleting command exits **5** in non-interactive mode. That is the gate working: ask the user, don't work around it. With `--yes`, printer file names must be **exact**.
6. `pause`, `resume`, `light`, `speed`, `fan` act on a running print; use them when asked. Resuming a job interrupted by a power loss counts as a start and is refused here; it belongs on the printer screen.
7. **Deliberate interlocks** (don't fight them): motion (`home`, motion G-code, `restart`) needs the printer confirmed idle over ~15 s; while it is busy only harmless G-code goes through (heaters with `--force`); raw G-code can never start a print; pause / stop never fall back to Moonraker on a Creality printer.

## The K2's preparation phase: don't panic, don't re-send

After the user presses Print, the K2 runs about **4 minutes** of preparation (self-check, z-align, nozzle cleaning, platform detection, probing, bed mesh, heating) before the first layer. During that time `status --json` shows `"state": "printing", "phase": "preparing", "progress": 0` and the line reads `Preparing... [0% Done]`. That is normal. **Never cancel or re-send a job because it "isn't starting" during this phase.**

## Commands

| Goal | Command |
|---|---|
| Health check | `doctor --json` (`--slice-test` also slices a 20 mm cube) |
| Find printers | `detect --json` / `detect --scan --json` |
| What is it doing | `status --json` (`state`, `phase`, `progress`, `layer`, `remaining_s`, `eta`, temps, `speed`, `busy`, `start_locked`) |
| Progress line once | `watch --once` → `Printing... [42% Done] ▕█████░░░▏ layer 37/80 · 9m left (17:42) · 220/220°C 50/50°C` |
| Follow until finished | `watch --until-done --json` in the **background**; NDJSON lines, last line `{"state": ..., "final": true}`. Exit 0 = completed, 6 = cancelled/failed, 7 = `--timeout` reached while still printing. `--notify` = desktop toast on done/paused/failed |
| Does it need supports? | `supports model.stl --json` (areas with positions) and `--preview` (PNG: orange = needs support, yellow = bridge, red = starts in mid-air, numbered like the list) |
| Slice only | `slice part.stl [--layer 0.2] [--filament "Generic PLA"] [--infill 15] [--supports] [--brim 5] [--walls 3] [--copies N] [--scale 120] [--set key=value] [--preview] --json` |
| Check a job | `print part.stl --dry-run --preview --json` (printer state + slice + estimate + preview + support verdict; works while another print runs, "busy" then shows in `warnings`) |
| Hand a job to Creality Print | `print part.stl --json` (or a local `.gcode`): slices, checks, **opens it in Creality Print**. The answer has `"handoff": true` and a `next` sentence for the user. With `--watch` it waits up to 15 min for the user to press Print, then follows the job |
| A file already on the printer | start it from the printer screen (Files) or Creality Print's device page; `start` only explains this |
| Speed mode | `speed silent\|stable\|standard\|ultra\|<pct>` once the job runs (`speed` alone shows it). During the ~4 min preparation the wish is cached and set once the first layer starts |
| Pause / resume | `pause --json` / `resume --json` |
| Stop the print | `stop --yes --json` (works during preparation too) |
| Emergency stop | `estop --yes`, later `restart --yes` |
| Files on the printer | `files --json [search]` (printer's own time/material per file), `download <name>`, `delete <exact name> --yes` |
| Past jobs | `history --json --limit 10` |
| The printer's own logs | `logs klippy --grep CANCEL --lines 100 --json` (noise filtered; `moonraker` for the other log) |
| Printer facts | `info --json` |
| Slicer profiles | `profiles filament\|process\|machine --json [--search PLA]` |
| Light / fans / temps | `light on\|off\|toggle`, `fan --part 50`, `temp --nozzle 200 --bed 60 --yes`, `cool` |
| Raw G-code | `gcode "M117 hi"` |
| Settings | `config show`, `config set host 192.168.x.y`, `config set filament "..."` |
| Human dashboard | `dash` (full screen, keys p/r/s/l/q; not for agents) |

## Typical agent flows

**"Print this STL on my K2"**
1. `print model.stl --dry-run --preview --json`. Report time, grams, layers, show the `preview` PNG.
2. If `support_suggestion.needs_supports` is true, say so in one line ("[!] Supports suggested: 2 overhang areas, largest 440 mm² at z=47"), offer to show `supports model.stl --preview --json` (the numbered picture plus positions), and ask: add supports (re-run with `--supports`) or print without?
3. When the user wants it printed: `print <gcode path from step 1> --json` → it opens in Creality Print. Pass on the `next` sentence: check the preview, press Print, pick Flo Drucker, bed clear.
4. Start `watch --until-done --json --notify` in the background (it waits for the job to show up). Tell the user the K2 prepares for ~4 min before the first layer.

**"How far is my print?"** → `watch --once` (or `status --json`): answer with the `Printing... [NN% Done]` line, time left and ETA.

**"Stop it"** → `status --json`, say "Stopping `<file>` at NN%, this can't be resumed", then `stop --yes --json`.

**"Print it silent / faster"** → `speed silent` (or `stable`, `standard`, `ultra`) once the job runs. The K2 calibrates at standard speed, so a wish made during preparation is cached, and a small background guard sets it once the first layer starts. A later manual change wins.

**"Something went wrong"** → `status --json`, then `logs klippy --lines 120 --json` (add `--grep` for a keyword). Report what the printer logged; don't guess.

## Defaults and behaviour worth knowing

- **Slicer defaults = what is selected in Creality Print** (`Creality.conf` → `presets`): for this user K2 0.4 nozzle, 0.20mm Standard, Generic PLA.
- **Thumbnails**: the CLI renders the 96/300 px preview the K2 screen shows (the headless slicer writes none).
- **Formats**: STL, OBJ, AMF, 3MF. **Mesh-only 3MF** (OpenSCAD/trimesh exports) is flattened to one STL with the plate layout kept. **Project 3MFs** go in as projects; one from another slicer (Bambu/Orca/newer version) that the engine refuses is sliced by its geometry with the K2 profiles, and the JSON `notes` say so (tell the user its own settings weren't used). **STEP** is converted with OpenCascade when it's installed (`pip install cadquery-ocp`), otherwise the CLI asks for STL/3MF.
- **Supports check** after every slice without `--supports`. Overhangs flatter than 30° from horizontal (the K2 profile's threshold) that aren't held by walls count; short spans between walls count as bridges (fine without support). `--no-support-check` skips it, `--support-angle` changes the angle.
- **IP changed?** If the saved printer doesn't answer, the CLI scans the LAN once and only accepts the printer with the same name.
- A failed slice keeps the slicer log at `~/.creality/last_slice.log` and names the reason.

## How it works (for debugging)

- **Moonraker** on port 7125: status, files, history, logs. No login on stock K2 firmware.
- **Creality websocket** on port 9999: `state` (0 idle, 1 running incl. preparation, 2 done, 4 stopped, 5 paused, 7 stopping), time left, light, fans, speed mode, per-file estimates. Pause / resume / stop / speed go this way, exactly like Creality Print, with no Moonraker fallback on Creality printers.
- **Slicing**: `CrealityPrint.exe --cli --slice 0 --load-settings "machine.json;process.json" --load-filaments filament.json --outputdir DIR --need-gcode-file model.stl` with the stock profiles' `inherits` chains flattened. **Handoff**: `CrealityPrint.exe <file.gcode>` opens the file in the app.
- Model codes: F021 = K2, F008 = K2 Plus, F012 = K2 Pro, F016 = K2 SE.
- Exit codes: 0 ok · 1 error · 2 usage · 3 Creality Print missing · 4 printer offline · 5 refused / needs `--yes` · 6 print ended cancelled or failed · 7 watch timed out while still printing.

## Tests

`python -m unittest discover -s tests` (from this folder) runs the suite against `tests/fake_k2.py`, a fake K2 (Moonraker + websocket with a simulated preparation phase, print, speed modes, power loss), plus real slices with Creality Print. It never touches the real printer. Run it after changing `creality.py`.

The user's setup: Creality K2 "Flo Drucker", 260 × 260 × 260 bed, 0.4 nozzle, black PLA, prefers one-plate, support-free prints.
