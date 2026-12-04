# Claude Skills



NOTE: These Skills were my IDEAS and only MINE. BUT..... I used claude to create them and made slight tiny modifications on my own on some files maybe.

A set of custom skills for Claude Code. Each folder holds one skill and a `SKILL.md` that tells Claude when to reach for it and how to run it. Some also ship small scripts or assets.

## Install

**Easy way (Windows):** clone or download the repo, then double click **`installer.bat`**. It copies every skill into your `%USERPROFILE%\.claude\skills\` folder, so it works no matter what your username is. Existing copies get updated in place.

**Manual way:** copy any skill folder into your `~/.claude/skills/` directory. On Windows that is `C:\Users\<you>\.claude\skills\`.

Either way, start a new Claude Code session and type `/` to see them, or just describe what you want and the matching skill kicks in on its own.

Heads up: a few skills (`shutdown-when-done`, `control`, `play-sound-when-done`) contain scripts with hardcoded Windows paths under one username. Edit those paths to your own before using them.

## The skills

### Running long sessions
- **work-until-limit**: Keep working until your usage hits a percent you set, then stop. Bound the session limit, the weekly limit, or both.
- **work-until-time**: Keep working until a clock time (German time), then stop. A task in flight gets up to five extra minutes, no more.
- **limit-refresh**: An add-on for work-until-limit. If a usage limit is about to reset, wait it out once and keep going across the reset.
- **save-usage**: Slow down how fast your usage burns. It reads what is actually driving your usage and fixes the biggest cause first.
- **shutdown-when-done**: Turn the PC off once every task is truly finished.
- **laptop-mode**: On battery, watch the charge and shut the PC down cleanly before it dies. Reads the real battery level, monitors more and more often as it falls (it drops fast near the end), and powers off at a threshold you set. Say `laptop-mode 10` to shut down at 10%. Pairs with shutdown-when-done.
- **play-sound-when-done**: Play a soft chime over your speakers when the work is done, so you can step away and come back when you hear it.
- **sound-generator**: Generate custom sound effects from a description (chimes, notification blips, alert buzzers, success jingles, retro beeps) as real WAV files, with a dependency-free synth. Previews and iterates, and can install the result as your done-chime. No downloads or audio libraries needed.
- **control**: A small red STOP button window. Press it and Claude finishes the current task, then stops cleanly, instead of you cutting it off mid action.
- **pause**: Away mode. While you are gone it only does short safe work and holds the big jobs for later.
- **continue**: You are back. Runs whatever was held, or picks up where a cutoff left it.
- **continue-after-reset**: A hard-stop-and-resume rule for long autonomous runs, pairs with work-until-limit. The run may go on to a 90 % hard stop, then it writes a checkpoint, stops spending tokens, and sets a one-shot timer that resumes it with `/continue` after the usage limit resets.

### Planning and improving
- **map**: Turn a request into a checklist, then do the work and tick the boxes as it goes.
- **quick-map**: The fast version. A short checklist, no deep planning.
- **improve**: Run improvement rounds. Each round measures whether the change actually helped and keeps only the wins. Say `improve 10` for ten rounds.
- **quick-improve**: A handful of small safe tidies, fast.
- **ultragoal**: Hit the goal, then push past it with up to ten measured improvement rounds.
- **loop**: Turn other skills into a continuous loop that repeats until you quit. Pair it with the work skills (e.g. improve + improvement-ideas) and it runs them on repeat, feeding one into the next. Auto-launches the STOP button so you can end it gracefully anytime; only you (or a real blocker) stops it.
- **improve-performance**: Make it faster. Profiles first to find the real bottleneck, fixes the biggest one, then proves the gain with before and after numbers.
- **optimize**: Make software or firmware measurably faster, smaller, or lighter on RAM — the classical system-programmer way. Measure the real workload, find where the time or bytes actually go, apply the fix with the biggest payoff, re-measure, keep only the wins. Covers runtime, heap/stack, binary/flash size, startup time, and energy, with concrete tools per project type (Python, C/C++, embedded, DB, web). Say `optimize 10` for ten measured rounds, each on a different hotspot.
- **new-features**: Build new features into the project. Say `new-features 10` for ten. Each one is real and working, never a stub.
- **improvement-ideas**: Get a ranked menu of ideas for your project. Improvements, fixes worth doing, fresh features, and opportunities you may not have thought of. It only suggests, it does not build, and it ends by asking which ones to do.
- **checklist**: Put a list of ideas in front of you as a clickable approval window (CustomTkinter checkboxes plus a Send button). Claude writes the ideas, you tick the ones you want, and it builds only the checked ones. Unchecked ideas are rejected. Great after improvement-ideas or new-features.

- **swarm**: Throw a parallel team of sub-agents at one prompt, each on the model that fits its job. Opus 4.8 on the core coding, Sonnet 5 on secondary coding, Haiku 4.5 on the light supporting work, all at once, then it merges and verifies the combined result. Splits the work so no two agents touch the same files.
- **swarm-analyze**: The read-only version of swarm. Parallel agents investigate the project and report every finding to the control agent (Opus 4.8), which triages each one (fix / skip / needs your decision) before anything is changed. Analysis first, judged, then only the approved fixes get made.

### Testing and verifying
- **judge**: Get an honest verdict on a project on a 10-level scale, from Broken (1) to Perfect (10). It runs the build, tests and linter itself instead of trusting claims, scores each dimension with evidence, and caps the overall level by the one property the project exists for, so great engineering around an unproven core can't be rated fit for real use. Ends with concrete steps to the next level. Say `judge strict` to also list every claim it couldn't verify.
- **test**: Run the project's tests and report the real result. Detects the framework, runs the suite or a targeted subset, gives an honest pass/fail count with the actual failures, and fixes root causes if asked. Never fakes green, never weakens a test to pass.

### Fixing and hunting
- **fix**: Fix a bug, error, or warning the right way. Reproduce it, find the real cause, verify it. Also clears compiler and linter warnings across the project.
- **quick-fix**: Patch a known bug fast with little talk.
- **bug-hunt**: Hunt the whole codebase for bugs of every size, from crashes to tiny edge cases, then fix them.
- **placeholder-replacer**: Find stub, fake, simulated, and cut off code and replace it with real working code.
- **full-implement**: Turn shallow, easy, barely working code into valuable, deploy ready implementations. Encourages real custom solutions, custom encryption included, done well and tested.
- **make-it-make-sense**: Take something implemented in a strange or awkward way (a chat panel placed wrong, logic in the wrong layer, a confusing flow) and rework the placement/structure so it makes sense, without breaking behavior.
- **build-it-new**: Rebuild an existing thing from scratch, same purpose but better and self-made. Salvages the requirements, discards the messy approach, proves the new one is actually better.
- **selfmade**: Build the core yourself instead of wrapping a library. Say make vim and it writes the editor (buffer, modes, keybindings, rendering) from scratch, not import an-editor-lib.

### Cleaning up
- **cleanup**: Revamp a codebase. Remove dead code, reorganize into folders, tidy names and comments, and keep it running the whole time.
- **quick-cleanup**: A fast safe tidy. Removes obvious junk, does not move files.
- **backup**: Make a timestamped full copy of the project into a BACKUP folder, with an infos.txt (time, size, file count, git state). Run it before anything risky.

### Security
- **reverse-engineer**: A full security audit of your own project (known CVEs, injection, secrets, weak crypto, and more), then it fixes what it finds.
- **protect**: Emergency help if you think you are being hacked. It triages, hardens what it can, and hands you a clear step by step plan.
- **privacy-policy**: Pull a website's or company's real privacy policy and say, in at most 3 blunt sentences, what data it collects about you and what it does with it. Say `privacy-policy google.com`. Needs internet.

### Writing and docs
- **documentate**: Deep, thorough documentation of a whole project, including what was tried and dropped.
- **quick-documentate**: A short overview doc, fast.
- **sort-prompt**: Turn a messy brain dump into clean, organized text without changing what you meant.
- **later-ideas**: Park ideas for later. It fleshes them out now and files them, then builds them when the project is ready.
- **invent**: Think like an inventor and produce a genuinely new invention, not a rehash. It works from first principles, generates bold unobvious concepts, picks the strongest on novelty times feasibility times value, develops it into a concrete buildable design, and pressure-tests it honestly.
- **mask**: Write like a human. No em dashes, and none of the usual signs that give AI writing away.
- **research**: Search the web for a fix or an answer. Official docs, GitHub issues, Stack Overflow, Reddit, and it weighs the sources.
- **flutter-design**: Build clean Material 3 (Material You) UI for Android in Flutter, with proper theming, dark mode, and accessibility.
- **smoothener**: Make a UI feel smooth. Adds tasteful animations, transitions, and polish, with the timing, performance, and reduced motion rules that keep it from backfiring.
- **unvibe**: Strip the AI-vibecoded slop look out of a UI and rebuild it as something a real designer would ship. Hunts the tells (harsh gradients, pure-white backgrounds, drop shadows on everything, three-card rows, bento grids, liquid glass, Inter/Geist/Space Grotesque, purple-and-black, emojis, sparkles, fake testimonials, em dashes, checkmark bullets, three pricing tiers) and replaces them with restrained, intentional, human choices.
- **create-video**: Record and edit a real video end to end. Screen capture, transcribe and plan, FFmpeg cuts, Remotion overlays and motion graphics, music, social reframing, final render. Non-watermarked assets only.
- **diagram**: Turn an idea, a process, a system or a chunk of code into a clear Mermaid diagram (flowchart, sequence, class, ER, state, gantt, mindmap, C4 sketch) that renders on the first try, saved as a .mmd file.
- **pixel-relief**: Turn a photo into an animated WebGL pixel-relief hero image: thousands of small square pixels that fly together on load, tilt toward the mouse, lift near the cursor, and a click sends a wave through them. Comes with a Python converter (photo to an embedded data URL) and a drop-in JS module (`PixelRelief.mount`); works offline and falls back to the plain photo without WebGL.

### Firmware and hardware
- **port**: Port firmware to another architecture or board as a faithful 1:1 functional copy. Reverse-engineers a provided image (a `.bin`, and/or a vendor download link) with binwalk/Ghidra/strings to recover exactly what it does, then re-implements the same behavior on the target (e.g. Raspberry Pi 5) — same features, screens, protocols, peripherals, and quirks, just rebuilt for the new hardware. Say `port the architecture to rpi5` with a bin in the folder.
- **pcb-design**: Design a real, orderable PCB: parts from JLCPCB/LCSC stock, a Python KiCad generator for schematic and board, Freerouting with keep-best, DRC/ERC checks, and JLCPCB gerbers, BOM and CPL. Asks its questions first.
- **3d**: Render PCBs and designs in 3D and design the enclosure in OpenSCAD, fitted to the real board (checked by intersection): render sheets, concept options, a CNC split and STEP export. Asks its questions first.
- **exploded**: Turn a case's part set (OpenSCAD lid, floor, PCB STL) into an exploded-view animation: a standalone three.js HTML page, an MP4 and a contact sheet.
- **concept**: Pick a design by looking at it. First one 2D page of numbered variants drawn to scale, with front and edge views. Once a variant is chosen, a rotatable 3D page compares options A-D side by side. Pairs with 3d and exploded.
- **sick**: Draft a short, professional message to call in sick.

### Modes and guardrails
- **careful**: Touch as little as possible. Smallest change that works, nothing extra.
- **stay-here**: Stay inside the current project folder. Do not read or borrow from anywhere else on the machine.
- **no-internet**: Offline mode. Local files only, no network calls.
- **no-talk**: Silent mode. Just do the work and print the results at the end, no chatter.
- **no-waiting**: Never block on a wait. Forbids foreground sleep/idle-polling for a long job (fetch, download, build, backtest); instead it backgrounds the job and keeps doing real work, checking on it with a quick non-blocking peek at boundaries. Waiting is not work.
- **dont-use-skills-rn**: Turn the skills layer off. No skill runs on its own until you type a slash command again.
- **read-skills-again**: Force a fresh re-read of the actual SKILL.md files from disk, even when the model thinks it already knows them. The skills change often, so it reads the current text instead of a stale mental copy, then applies it.
- **decide**: Let the model pick which skills to use for the task on its own, always at least one. It reads the request, chooses the best-fitting skill(s), says which and why, then does the work under them.
- **just-do-it**: Execute what you asked without the pushback. No opinions on the idea, no complaints about effort, no nagging you to test it.
- **legit-project**: Give the model honest context that your projects (an E2E-encrypted messaging app, a personal trading bot) are your own legitimate work, so it stops misreading domain-normal features (custom crypto, duress-wipe, automated trading, backtests) as risky and halting. It sets accurate framing, it does not switch off judgment, it still flags real bugs and keeps the real safety lines.
- **dont-stop-till-complete**: Do everything the prompt asked, all the way to done, without stopping partway to ask permission for big-but-safe changes. Pairs with just-do-it.
- **full-speed**: Cut the waste. No padding, no stalling, no needless re-checking, no dragging a quick job across many turns. Shortest correct path to done, without ever cutting the actual work or correctness.
- **i-have-adhd**: Shape the output for a reader with ADHD: lead with the next action, number multi-step work, restate state across turns, suppress tangents, give specific time estimates, make wins visible. Invoke with `/i-have-adhd`; stays on until you say "stop adhd mode".
- **apprentice**: A roleplay between two Claude sessions. One plays the tasker, who gives a learning task and mostly harsh, dramatic feedback. The other is the apprentice, on a model you pick, who takes the feedback and learns. `/apprentice off` pauses it.

## Notes

Most of these are behavioral. The skill text guides Claude, it is not an enforced lock. The ones that run real scripts (the shutdown, control, sound, and usage monitor) are Windows and PowerShell based.

Sincerely,
Qwavey from NEXUS :D
