# creality CLI: changes

## 2026-12-10

Built in one day: CLI, `/creality` skill, fake printer and test suite.

**Printing model (owner's decision after the nozzle crash, see `INCIDENT-2026-12-10.md`)**
- `print` / `send` slice and check, then open the G-code in Creality Print. The owner presses Print there.
- The CLI's own start (`--direct`) is locked; only the owner can lift the lock (`creality unlock-starts`, interactive).
- Interlocks:
  - no Moonraker start on Creality printers
  - no start without the websocket
  - a 6-minute cool-down between starts
  - the printer is checked again right before a start
  - raw G-code can't start a print
  - motion only on a printer confirmed idle over about 15 s
  - no Moonraker fallback for pause/stop
  - a power-loss resume counts as a start

**Printer link**
- Status merges Klipper with Creality's websocket `state`, so the K2's ~4 minute preparation shows as `Preparing...`.
- `watch` only reports the end of a print after several polls confirm it, takes the verdict from the job history, and has exit codes 0/6/7 and optional desktop notifications.
- Auto-rediscovery when the printer's IP changes; it only accepts the same printer name.
- `logs` reads the printer's own klippy/moonraker logs with the noise filtered out.

**Slicing**
- Creality Print's engine with flattened stock profiles. Defaults come from the presets you have selected in Creality Print.
- Thumbnails for the K2 screen, rendered by the CLI.
- Mesh-only 3MF keeps its plate layout. 3MF projects from other slicers fall back to their geometry. STEP is converted through OpenCascade.
- `--copies`, `--scale`, `--preview`.
- Support check after every slice: `[!] Supports suggested` with numbered positions. `supports --preview` draws them.

**Other**
- Speed modes (silent / stable 50 / standard 100 / ultra 125), cached through the start calibration.
- Logo in colour, from the owner's ASCII art.
- `dash` full-screen dashboard.
- Every command answers in JSON, even when something fails internally.

**Tests**: `tests/` runs a fake K2 (preparation phase, flicker, power loss, late start, malformed replies) plus real slices.
