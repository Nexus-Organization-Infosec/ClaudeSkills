# creality CLI

Your K2 from the terminal: status, live progress, slicing with Creality Print's engine, send, start, pause, stop.

```powershell
python "$env:USERPROFILE\.claude\skills\creality\creality.py" doctor
```

To type just `creality ...` anywhere, add this folder to your user PATH once (new terminals pick it up):

```powershell
[Environment]::SetEnvironmentVariable("Path", [Environment]::GetEnvironmentVariable("Path", "User") + ";$env:USERPROFILE\.claude\skills\creality", "User")
```

Then:

| | |
|---|---|
| `creality` | logo and help |
| `creality status` | what the printer is doing |
| `creality watch` | live `Printing... [42% Done]` line (Ctrl+C to leave) |
| `creality slice part.stl --preview` | G-code next to the model, plus the preview PNG |
| `creality print part.stl` | slice + check, then open it in Creality Print: you press Print there |
| `creality pause` / `resume` / `stop` | control the running print |
| `creality supports part.stl --preview` | where it would print in mid-air: numbered areas + a picture |
| `creality speed silent` | speed mode during a print (`silent`, `stable`, `standard`, `ultra`); `--speed` when starting |
| `creality trial file.gcode` | test the whole path: start, then cancel before anything prints |
| `creality dash` | full-screen live dashboard (p pause, r resume, s stop, l light, q quit) |
| `creality files`, `history`, `info`, `light on`, `temp --bed 60`, `cool` | the rest |

Every command takes `--json` (for scripts and AI agents) and `--printer <ip>`. Needs Creality Print installed
(`creality install` opens the download page). In Claude Code the `/creality` skill drives all of this.
Tests: `python -m unittest discover -s tests` (uses a fake printer, never the real one).

**Sending and starting are Creality Print's job**: the CLI prepares the file and opens it in the app. Its own direct
start (`--direct`) is locked since the 2026-12-10 nozzle crash (see `INCIDENT-2026-12-10.md`); only you can lift it, at
a terminal, with `creality unlock-starts` (type UNLOCK).
