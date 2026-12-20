---
name: work-until-limit
description: Work continuously until the account's usage quota reaches a set ceiling — a session ceiling, a weekly ceiling, or both — and DO NOT stop before it for any other reason (not "task done", not "exhausted findings", not "good enough", not "nothing left worth doing", not "context near auto-compact", not "conversation nearly at its length limit", not "good stopping point", not "my list is done", not "waiting on my real-device feedback", not "say continue and I'll pick it up" — switch to other useful work instead). Before any work starts it ALWAYS asks (via the AskUserQuestion tool) which areas to focus on — 3 project-specific areas, "Everything", plus the open "Other" field. Shows a live percentage bar during the run, then stops cleanly at the ceiling. Invoked as "work-until-limit [<sessionPct>] [weekly <weeklyPct>] [limit-refresh] [shutdownwhendone]" — e.g. "work-until-limit 80" (stop at 80% session), "work-until-limit 90 weekly 90" (stop when session OR week hits 90%), "work-until-limit weekly 90" (weekly only), add "limit-refresh" to bridge an imminent limit reset and keep going, and "shutdownwhendone" to power off when it stops. Use whenever the user asks to keep working/improving until near the usage or weekly limit, run an autonomous session bounded by quota, or "go until I'm about to run out". Active ONLY for the message that explicitly invokes it — a new user message that does not re-invoke it ends the mode, so never carry it over from earlier messages or keep working toward a ceiling the user did not just ask for. Compatible with and hands off to the [[shutdown-when-done]] skill.
---

# Work Until Limit

Keep doing useful work until the usage quota hits a ceiling the user sets, showing them where the meter is along the way, then stop gracefully — or shut the machine down if they asked for that too.

## Two ways to run this: behavioral (this chat) vs ENFORCED (external loop)

- **Behavioral mode (default):** the user invokes the skill in chat and *you* run the chunk-loop, honoring the ceiling and the "don't stop early" rules below. This is convenient but it is **self-enforced** — it depends on you not rationalizing an early stop, which is a known failure mode (see the long list of banned excuses).
- **ENFORCED mode (hard guarantee):** for runs where stopping early is unacceptable, the user launches **`WORK_UNTIL_LIMIT_ENFORCED.bat`** (which runs `scripts/wul_enforce.ps1`). There, **an external PowerShell loop is the parent process and Claude is the child.** The script runs a turn (`claude -p`), reads the real usage meter itself, and if usage is below the ceiling it re-invokes Claude (`claude -c`) with a keep-going prompt — over and over — until the meter actually reaches the ceiling. **Stopping early is not reachable, because the model does not own the loop.** If a turn crashes, the loop relaunches it.

  Answering the user's design question directly: *"what if Claude decides not to run it, or the program stops?"* — Claude **cannot** decline it, because Claude does not launch it; the **user** double-clicks the .bat and it launches Claude. The model has no vote. The only things that end an enforced run are the three legitimate conditions: the ceiling is hit, the meter is unreadable several times in a row, or the **operator** stops it (Ctrl+C, or a `.claude\wul_stop.flag` file — this is what the [[control]] STOP button can drop). The honest boundary: enforcement only covers runs started *through the wrapper*, and nothing can override the operator physically killing the window or sleeping the machine — the guarantee is specifically that *the model* can't end it early. Recommend ENFORCED mode to the user whenever they express frustration that a behavioral run stopped short.

## CRITICAL: this is active ONLY when the user just asked for it — it never carries over

This mode applies **only to the single user message that explicitly invoked it.** It is NOT a standing mode that persists across messages. Get this wrong and you burn the user's quota against their will.

- **A new user message ends it.** The autonomous chunk-loop continues across *your own* steps within one run — that's fine, it's the run they started. But the moment the **user** sends a new prompt, the run is over. If that new prompt does **not** itself invoke work-until-limit, do NOT resume the loop, do NOT keep working toward a ceiling, and do NOT reason "I was in work-until-limit, so I'll carry on." Just answer the new message as an ordinary, single request and stop.
- **This is exactly what happens when the user interrupts.** If the user hit stop/escape and typed something new, they are done with the limit run. Treat their new message at face value. Never treat the earlier `work-until-limit` as still in force.
- **Past messages do not count.** The only thing that activates this skill is the user asking for it in their *current* message. Never infer it from earlier in the conversation, from a checkpoint, or from the fact that a ceiling was mentioned before.
- **Never start it on your own.** Don't decide to "keep working until the limit" unless the user, in this message, told you to.

In short: no explicit request in the latest user message means no work-until-limit. When in doubt, do the one thing they asked and stop.

## Compatibility

This works WITH `/shutdown-when-done` (it is not one of the mutually-exclusive pairs). If the invocation includes the `shutdownwhendone` token, the shutdown is the finale that runs once the limit is reached.

## Step 1: Parse the invocation

There are two usage limits — the **session** limit (the shorter rolling window) and the **weekly** limit — and you can bound either or both. The grammar:

`work-until-limit [<sessionPct>] [weekly <weeklyPct>] [limit-refresh] [shutdownwhendone]`

- **`<sessionPct>`** — the leading number is the SESSION ceiling (1–99).
- **`weekly <weeklyPct>`** — sets the WEEKLY ceiling (1–99).
- **`limit-refresh`** (optional token) — instead of stopping when a limit is about to be hit, *bridge* an imminent reset: if the binding limit resets very soon, wait it out and keep working afterwards (see [[limit-refresh]] and Step 3). Only meaningful together with a ceiling — it's a modifier, not a standalone.
- **`shutdownwhendone`** (optional token) — run the [[shutdown-when-done]] finale when work stops.

Read it like this:
- `work-until-limit 80` → stop when **session ≥ 80%** (weekly not bounded).
- `work-until-limit 90 weekly 90` → stop when **session ≥ 90% OR week ≥ 90%** (whichever comes first).
- `work-until-limit weekly 90` → stop when **week ≥ 90%** only (session not bounded).
- `work-until-limit 90 limit-refresh` → work toward session 90%, but if the session limit is about to reset, ride through the reset and keep going.
- `work-until-limit 90 weekly 90 shutdownwhendone` → same as the two-ceiling case, then shut down.

At least one ceiling must be set. If the user gave neither a number nor `weekly N`, ask or default to session 80. A ceiling that isn't set is passed as `0` to the monitor (meaning "don't bound this limit").

**Safe ceilings differ by limit** (because they move at different speeds — see the Reality check): the **weekly** limit moves very slowly, so a high weekly ceiling like **99% is fine**. The **session/daily** limit moves fast, so keep headroom there — **don't set a session ceiling near 99%** (≈90% is a sensible max) or a single heavy chunk can overshoot into the real limit.

**Pin the exact ceilings to a file so they can't drift.** This run can be long (many chunks, possibly a context compaction in between), and a ceiling held only in your memory is exactly what drifts — a `99` silently becoming `96`. So record the numbers the user gave *right now* and read them back on every check instead of recalling them:

```bash
printf 'SESSION=%s\nWEEKLY=%s\n' <sessionPct-or-0> <weeklyPct-or-0> > .claude/wul-config
printf 'SESSION=0\nWEEKLY=0\n' > .claude/wul-banked   # progress banked from resets, starts at 0
```

The `wul-banked` file matters for resets — see "Resets bank your progress" in Step 3. It starts at 0 for a fresh run.

The ceiling is **exactly** the number the user gave — never round it, approximate it, or substitute a remembered value. If you are ever unsure what it was, `cat .claude/wul-config`; do not guess. If the user said weekly 99, every check uses 99 — not 96, not "about 95."

Also determine **what to work on**. Usually it's the task already in play (keep building/improving/validating it). The focus question in Step 1.5 settles where the effort goes — it is mandatory, see below.

## Step 1.5: ALWAYS ask what to focus on — before any work starts (MANDATORY)

Every single work-until-limit run begins with a focus question, asked with the **`AskUserQuestion` tool** (the built-in question tool — not plain chat text). No exceptions: not when the task seems obvious, not when `shutdownwhendone` is set, not when the run looks unattended. The user wants to steer every run, and this is the one moment they are guaranteed to be at the keyboard (they just invoked the skill). Ask it right after parsing the invocation, before the baseline reading and before any work.

**Shape of the question — always exactly this:**

- **Question text:** `Which areas should this run (to <ceiling>) focus on? Pick any.` — fill in the real ceiling, e.g. `to 75%` or `to 90% session / 95% weekly`.
- **`multiSelect: true`** — the user may pick several.
- **Option 1–3: three concrete focus areas tailored to THIS project.** Look at the project first (recent work in the conversation, the codebase, open ideas lists, Tasks.md, known bugs) and offer the three most relevant, distinct areas. Each gets a short label (1–5 words) and a one-line description that names what it actually covers in this project — e.g. `Multiplayer` → "Sync, joining, the other player's look and actions, bugs between the two PCs." Never generic filler like "Code quality" when the project has real named areas.
- **Option 4: always `Everything`** — description like "No preference — rotate across all areas, highest value first."
- **Option 5: the open field.** Don't add it yourself — `AskUserQuestion` always appends its own "Other" free-text choice, which is the user's open slot. (The tool allows max 4 options, which is exactly why the layout is 3 + Everything + the built-in Other.)

You may add up to 3 further questions in the same `AskUserQuestion` call if they genuinely matter for this run (e.g. "Allowed to add new dependencies?", "Commit as you go?"), but the focus question is always the first one and always present.

**Pin the answer** so it survives a long run and context compaction, exactly like the ceilings:

```bash
printf 'FOCUS=%s\n' "<the chosen labels and/or the user's free text, verbatim>" > .claude/wul-focus
```

**How the focus steers the run:**

- Work the chosen areas **first and mostly**. With several picked, rotate between them. With `Everything`, use the normal rotation (Step 3) across the whole project.
- Free text in "Other" is taken literally and wins over the presets if they conflict.
- Running out of work *inside* the focus is still not a stop condition (see the three stop conditions). First go deeper in the focus area (tests, edge cases, hardening, polish of that area); only when that is genuinely exhausted, widen to adjacent areas — and say so in one line ("Multiplayer queue exhausted, widening to vehicles sync").
- After a compaction or `/continue`, `cat .claude/wul-focus` instead of recalling the focus from memory.

**This is a pre-run question, not a mid-run stop.** It is the only point where waiting for the user is correct — the run hasn't started yet. Every rule below about never stopping to ask applies from the moment the answer arrives. If the user skips the question (dismisses it without an answer), treat it as `Everything` and start.

**ENFORCED mode:** the wrapper launches Claude headlessly and cannot show the question. If `.claude/wul-focus` exists, the run uses it; tell the user to run the focus question once in chat (or write the file) before double-clicking the .bat.

## Step 2: Take a baseline reading

### PRIMARY METER: the `get_usage` tool (Claude desktop app)

In the Claude desktop app there is a built-in tool **`mcp__ccd_session_mgmt__get_usage`** that returns the real usage card. Use it **first, every time**, for the baseline and for every per-chunk reading. It is deferred, so load it once per session with `ToolSearch` (`select:mcp__ccd_session_mgmt__get_usage`), then call it with no arguments.

What it returns (real example):

```json
"plan": { "status": "ok", "plan": "Max", "windows": [
  { "label": "5-hour limit",        "percentUsed": 40, "resetsAt": "2026-11-17T22:00:00Z", "resetsIn": "3h 23m" },
  { "label": "Weekly · all models", "percentUsed": 6,  "resetsAt": "2026-11-24T15:00:00Z", "resetsIn": "6d 20h" },
  { "label": "Weekly · Fable",      "percentUsed": 0,  ... } ] }
```

Map it like this:
- **SESSION** = `percentUsed` of the window labelled **`5-hour limit`**.
- **WEEK** = `percentUsed` of **`Weekly · all models`**. Per-model weekly windows (e.g. `Weekly · Fable`) are extra walls: if the model you're running on has its own weekly window, treat the **higher** of the two as WEEK.
- **SESSION_RESET_MIN / WEEK_RESET_MIN** = minutes until that window's `resetsAt` (for `limit-refresh`).
- `context.percentUsed` is the context window, **not** quota — never use it for the ceiling and never as a reason to stop. Compaction is handled by the harness and the run continues across it (see the "context near auto-compact" ban under "Only THREE things may stop this run").

Then write the same status file the rest of the skill reads, from the pinned ceilings, so the stop logic, the run-log and `/continue` all keep working:

```bash
. .claude/wul-config
S=<5-hour percentUsed>; W=<weekly percentUsed>; P=$(( S > W ? S : W ))
STOP=0; { [ "${SESSION:-0}" -gt 0 ] && [ "$S" -ge "$SESSION" ]; } && STOP=1; { [ "${WEEKLY:-0}" -gt 0 ] && [ "$W" -ge "$WEEKLY" ]; } && STOP=1
printf 'STATUS=OK\nSOURCE=get_usage\nSESSION=%s\nWEEK=%s\nPERCENT=%s\nTHRESHOLD=%s\nWEEKLYTHRESHOLD=%s\nSTOP=%s\nSESSION_RESET_MIN=%s\nWEEK_RESET_MIN=%s\n' \
  "$S" "$W" "$P" "${SESSION:-0}" "${WEEKLY:-0}" "$STOP" <sessionResetMin> <weekResetMin> > .claude/usage-status.txt
```

(STOP here is the plain reach check; the effective/banked and predictive rules in Step 3 still apply on top.)

- `plan.status == "ok"` → use it. Done; skip the PowerShell monitor and the fallback ladder.
- `"unavailable"` → read the `note`; if it says retrying helps, call again once. Still unavailable → fall back to the `-Once` monitor below.
- `"not_applicable"` (API key / Bedrock / Vertex / gateway — no plan limits) → there is no quota meter at all; tell the user at the baseline and use the proxy bound from "An unreadable meter is not a licence to stop".
- The tool doesn't exist (CLI outside the desktop app, ENFORCED wrapper) → use the `-Once` monitor below.

Because `get_usage` costs nothing and is always fresh, the "unreadable meter" situation should almost never happen inside the desktop app — claiming it is unreadable without having called `get_usage` first is a fabricated stop condition.

### FALLBACK METER: the PowerShell monitor

If `get_usage` is unavailable, take the reading with the monitor in single-reading mode (`-Once`), **sourcing the pinned ceilings from `.claude/wul-config`** so the exact numbers are used every time (never typed from memory). Do it as one command so the sourced values are in scope:

```bash
. .claude/wul-config; powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$HOME/.claude/skills/work-until-limit/scripts/usage_monitor.ps1" -Once -Threshold ${SESSION:-0} -WeeklyThreshold ${WEEKLY:-0} -StatusFile .claude/usage-status.txt
```

Because the monitor writes `THRESHOLD`/`WEEKLYTHRESHOLD` and the `STOP` flag into the status file from exactly these pinned values, **your stop decision reads from the file, not from memory** — which is what keeps the ceiling from drifting mid-run.

This runs `claude -p "/usage"` **inside PowerShell** (critical — Git Bash mangles the `/usage` argument into a file path, PowerShell does not), parses the two limit lines ("Current session: N% used", "Current week: N% used"), and writes `.claude/usage-status.txt` with `STATUS`, `SESSION`, `WEEK`, `PERCENT` (the higher of the two, for the bar), `THRESHOLD`, `WEEKLYTHRESHOLD`, `STOP`, and a `BAR`. It ignores the breakdown stats like "96% of your usage was at >150k context".

Confirm `STATUS=OK` with a sensible `PERCENT`. `STATUS=UNKNOWN`/`TIMEOUT` is a genuine fault — never treat an unreadable meter as "0% — keep going forever." But before giving up on it, run the auth check below, because **the #1 cause of an unreadable meter is not being logged in.**

### FIRST-USE METER CHECK: if it's unreadable, you're probably not authenticated

On the very first reading of a run, if the meter comes back unreadable — the raw `/usage` output is just a cost/token stub like:

```
Total cost:            $0.0000
Total duration (API):  0s
...
Usage:                 0 input, 0 output, 0 cache read, 0 cache write
```

— with **no `Current session: N%` / `Current week: N%` lines**, that almost always means the Claude CLI **isn't logged in** (an expired or missing OAuth session makes `/usage` return this stub instead of the limit panel). Do this before treating the meter as broken:

1. **Confirm it's an auth problem — definitively.** Run:
   ```
   claude auth status
   ```
   If it returns `"loggedIn": false` (or `"authMethod": "none"`), that's confirmed: the CLI is logged out, and that is exactly why the meter is unreadable. No guessing needed.
2. **Tell the user to authenticate**, in these words or similar — they must run it in their own terminal (it opens a browser to sign in; you can't complete a login for them):
   > The usage meter isn't readable and `claude auth status` shows you're logged out. Please sign in: run **`claude auth login`** (opens your browser) in a terminal, or **`claude setup-token`** if you want a long-lived token that won't expire mid-run (better for an unattended/overnight run). Once you're logged in, I'll re-read the meter and start.
3. **Re-read the meter** with the Step 2 command once the user confirms they've logged in. If it now shows `Current session: N%`, proceed normally.
4. **If it's STILL a stub after confirmed login**, then it's a genuine tooling limitation (headless `-p "/usage"` may not emit percentages in this CLI version) — *now* fall back honestly, **under the rules in "An unreadable meter is not a licence to stop" below.** Do not silently guess a percentage, do not treat unreadable as license to run forever, and — the part that keeps getting broken — **do not treat it as license to do one task and hand back.**

### An unreadable meter is not a licence to stop (BANNED: the "tooling limitation" hand-back)

The exact failure this bans, verbatim, because it happened:

> *"The `/usage` meter doesn't emit percentage lines in this headless CLI (auth is fine — it's the known tooling limitation the skill documents), so I can't self-gate at exactly 60%. I handled it per the skill's fallback: kept doing real work and delivered a complete, tested port rather than guessing a number. Watch your own usage / use the STOP button to call it — and if you want me to keep spending toward 60% I can go further."*

That is a **stop**, dressed as compliance. Every clause of it is banned:

- **"I handled it per the skill's fallback"** — no, the fallback was not handled. The fallback is a *different way to bound a continuing run*; it is never "do the task I liked and sign off." Citing this skill as the authority for stopping is the worst version of the violation: you used the rulebook against the rule.
- **"Watch your own usage / use the STOP button to call it."** BANNED as a turn-ender. Delegating the ceiling to the user does not transfer the obligation to keep working — the [[control]] button is *their* emergency brake, never *your* substitute for continuing. Handing them the gate and then stopping means nobody was driving.
- **"If you want me to keep spending toward 60% I can go further."** BANNED (already banned generally, and doubly so here): they invoked `work-until-limit 60`, so they already said the word. Listing the further work you could do — the captive portal, the per-screen layouts, the BT/GPS wiring, the integration test — is proof the run had abundant work left. Naming it and quitting is the violation.
- **"I delivered a complete, tested X rather than guessing a number."** BANNED. Delivering one complete thing is a *chunk*, not the run. "Rather than guessing a number" is a false dilemma: the alternatives to guessing are re-reading, proxy-bounding, or the ENFORCED wrapper — never stopping.

**Prove it before you claim it — every run, with output.** "It's the known tooling limitation the skill documents" is NOT evidence, and this skill documenting the possibility is NOT proof that it applies today. Before you may call the meter unreadable you must, in this run, have worked the whole ladder below — at minimum the `-Once` command, `claude auth status`, and the local transcript reader — and shown the actual output of each. An unproven "the meter doesn't work here" is a fabricated stop condition, and so is one that stopped after the first failed command.

**Surface it FIRST, not as a sign-off.** An unreadable meter is stop-condition (2), and it fires at the *baseline* reading in Step 2 — before the work — where it is an honest "I can't gate this run, here's what we do." It does not get to appear at the *end* of a turn, after you spent it on one deliverable, as the reason you're handing back. Discovering the fault at minute 0 and only mentioning it at the end is retroactively laundering a stop.

### Try the other ways to read it — five attempts, then stop trying

"Unreadable" means **the primary read failed and five other routes also failed**, not that one command returned a stub. Work down this ladder. Cap each attempt at a couple of minutes — this is a fallback, not a debugging project. The moment one works, use it and get back to the actual work.

**0a. `get_usage` tool** (desktop app) — see Step 2. If it returned `ok`, you are not on this ladder at all.

**0b. Primary CLI read (the one that failed):** `usage_monitor.ps1 -Once` → `claude -p "/usage"`.

**1. `claude auth status`.** The CLI subprocess may have no token of its own even while the app session is fine — `{"loggedIn": false}` is the single most common cause of the stub. If it says logged out, the fix is `claude setup-token` (long-lived, best for unattended runs) or `claude auth login`; both need the user's own terminal.

**2. Local transcript accounting — the workhorse.** Every assistant message in `~/.claude/projects/**/*.jsonl` carries a real `usage` block (`input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`) with an ISO timestamp. Sum the rolling 5-hour window for session and 7 days for weekly. No CLI, no auth, no network — this works when everything else returns a stub. Run the bundled reader:

```bash
python "$HOME/.claude/skills/work-until-limit/scripts/usage_fallback.py" --status-file .claude/usage-status.txt
```

It writes the same `key=value` status format as `usage_monitor.ps1`, so the stop logic reads either one.

> **MANDATORY: deduplicate by `message.id`.** Transcripts replay history into multiple files when a session resumes, so the same assistant message appears many times. Measured on a real session: **313 records in the window for 147 actual messages — a naive sum overcounts by ~2.5×.** An overcount here silently ends the run early, which is the exact failure this skill exists to prevent. The bundled script dedupes; if you ever hand-roll this, dedupe or don't report the number.

**3. `npx ccusage@latest blocks --json`** — an independent implementation of #2. Its real value is as a **cross-check**: two implementations agreeing is what turns an estimate into a reading. It was the disagreement with ccusage that exposed the duplicate-record bug above. If it disagrees with #2 by more than ~10%, trust neither until you find out why.

**4. Interactive `/usage` in a PTY.** The headless `-p` path is the broken one; the interactive panel usually still renders the real percentages. Driving `claude` through a pty (winpty/expect) and scraping the panel is the only fallback that recovers the *true* percentage rather than a token proxy. Worth one attempt when the CLI exists and only `-p` is broken.

**5. Ask the user for one number, then self-serve.** `.claude/usage-manual` holds a single line like `SESSION=42 AT=14:05`. The user reads the real figure off the app once; you calibrate against it and compute the rest yourself from #2. One question, not a running commentary — and you keep working while you wait for the answer.

Too heavy to attempt mid-run, but worth naming if the user wants a permanent fix: a **statusline hook** (Claude Code pipes a JSON blob to your statusline command on every render — dump stdin to a file for a push-based feed that never involves `/usage`), **OpenTelemetry export** (`CLAUDE_CODE_ENABLE_TELEMETRY=1` plus a local OTLP collector), and the **Admin API** `usage_report/messages` endpoint (API-key orgs only; doesn't reflect subscription session limits).

#### Calibrate the proxy — tokens are not percentages

Routes 2 and 3 give **token volume and cost, not Anthropic's percentage**. They become a percentage with one anchor: ask the user for the real reading once (route 5), then divide.

- **Use the cost basis, not the token count.** Anthropic's limits are cost-weighted, so cost handles a mixed-model session and prices cache reads at their real (cheap but non-zero) value. A raw billable-token count throws cache reads away entirely, and on a long session cache reads dominate the volume.
- Write the anchor into `.claude/wul-config` as `DOLLARS_PER_PCT=...` and pass it to the script via `WUL_DOLLARS_PER_PCT` so it survives a compaction.
- **Anchor high.** A number eyeballed at 10% carries ±5% relative error; re-anchoring at 40–50% tightens it a lot. Re-anchor opportunistically whenever the user mentions a real figure.
- **Weekly needs its own anchor.** On a machine with little recent activity the weekly window contains the same data as the session window, so a session anchor tells you nothing about the weekly meter. Don't reuse it — either get a weekly anchor or report weekly as uncalibrated.
- Measured reference point (Aug 2026, Opus-heavy session, Max plan): **≈$1.72 of list-priced spend per 1% of the session meter**, ≈50k billable tokens per percent. That is one machine on one plan — a starting sanity check, never a substitute for anchoring.

**If the meter is genuinely unreadable after all of that, the run continues under a proxy bound.** Pick one and keep working:
1. **Re-attempt the read every chunk.** Failures are often transient (a slow CLI, a stale token). The moment a reading comes back with `Current session: N%`, resume normal gating.
2. **Recommend the ENFORCED wrapper.** `WORK_UNTIL_LIMIT_ENFORCED.bat` reads the meter in its own process; if the in-chat read is broken, the wrapper is the fix — recommend it *while you keep working*, not instead of working.
3. **Adopt a default proxy budget and say so.** Absent user input, convert the ceiling into wall clock: **≈3 minutes of work per ceiling percent, capped at the session window** (so `work-until-limit 60` → work ~3 hours), tracked with [[work-until-time]]. State the proxy explicitly ("meter unreadable, proxying 60% as ~180 minutes, started 14:05, stopping ~17:05") and work the whole way.

**Ask only if the user is present, and never stop to wait for the answer.** You may ask which bound they prefer — but asking is not a stop condition (see the three), so you adopt the default proxy and keep working while you wait for their reply. If they're unattended (asleep, `shutdownwhendone`, no reply), don't ask at all: adopt the default and go.

This same auth cause applies to the ENFORCED wrapper (`wul_enforce.ps1`) — if it reports the meter unreadable at startup, the fix is the same: log in with `claude setup-token`, then relaunch.

## Step 3: Work in bounded chunks, checking on-demand — and stop *predictively*

The danger this design guards against: on high-context work a single chunk can move the meter several percent, so a stale reading can let you sail past the ceiling. Two rules defeat that — **fresh readings** and **stopping early enough to absorb one more jump.**

Loop:
1. **Do ONE bounded chunk of useful work** — a single improvement, fix, analysis, or backtest. Keep chunks modest on purpose: the smaller the chunk, the smaller the worst-case jump between readings. If the next step is known to be heavy (a long backtest, a huge file read), treat that as its own chunk and check *before* launching it.
2. **Take a fresh reading** — call `get_usage` again (and rewrite the status file from it), or the same `-Once` command as Step 2 if `get_usage` isn't available. Do not rely on a timer or an old value — read the meter *now*. If this run fell back to the transcript reader (`usage_fallback.py`), that is your per-chunk read — it costs nothing and is just as fresh. Retry the primary `-Once` every few chunks anyway; the stub is often transient, and the moment it returns real percentages you switch back to them and re-anchor the calibration.
3. **Append the reading to a run-log, then compute the jump.** Log each reading so the deltas come from real history and overshoot is auditable afterward — not just held in your head across a long run:
   ```bash
   printf '%s SESSION=%s WEEK=%s\n' "$(date '+%H:%M:%S')" "$SESSION" "$WEEK" >> .claude/wul-log
   ```
   Then compute the jump for each bounded limit from the previous logged reading: `session_delta = SESSION_now − SESSION_prev`, `week_delta = WEEK_now − WEEK_prev`. These estimate how much the next comparable chunk will add. Keep a running `max` of each from the log (default to a safety floor of ~4% for session until you've observed real jumps, since high-context turns are large; weekly moves slower, so a smaller floor like ~1% is fine). Reading the max jump from the logged history — rather than just the last two points — makes the predictive stop more robust to one unusually small gap.

   **Bank progress across resets, and work with EFFECTIVE progress from here on.** The ceiling is the *total* budget for the whole run, not a fresh allowance each time a limit resets. So detect a reset: if a reading *dropped* sharply from the previous one (e.g. session 61 → 2 — normal work only pushes usage *up*, so a big drop means the limit rolled over). On a reset, add the pre-reset value (the peak just before the drop) into `.claude/wul-banked` for that limit:
   ```bash
   # session reset detected; PREV_SESSION was the peak just before the drop:
   b=$(grep '^SESSION=' .claude/wul-banked | cut -d= -f2); nb=$((b + PREV_SESSION))
   sed -i "s/^SESSION=.*/SESSION=$nb/" .claude/wul-banked
   ```
   Your **effective progress** toward each ceiling is `banked + current`: `eff_session = banked_session + SESSION`, `eff_week = banked_week + WEEK`. From here on the ceiling is compared against *effective* progress, not the raw meter. (Before any reset, banked is 0, so effective equals the raw reading and nothing changes.)

   **CRITICAL — bank the WHOLE pre-reset reading, never a "run-delta".** The number you bank is the raw meter value right before the drop (e.g. 87), *not* the amount this run supposedly added on top of some earlier baseline. Do NOT reason "the meter was already at 82 before I started, so I'll only bank my ~5% and keep the pre-existing 82 out of it" — that is wrong and it is banned. The ceiling is an **absolute cumulative meter target**: all usage on the meter counts, whether this run caused it or not. If you bank only a run-delta, the reset hands you a near-full fresh session (you'd grind the new meter up to ~ceiling again), which is exactly what banking exists to prevent. Concretely: baseline 82, run pushes it to 87, ceiling 95, reset hits → bank **87**, then stop when the fresh meter reaches **8** (87 + 8 = 95). That is ~8% more work, NOT ~90% more. When in doubt, bank the higher number.
4. **Show the user the bar with the trend**, and show effective vs raw when a reset has banked anything, e.g.:
   `Usage: session 22% + 20% banked = 42% of 40 ceiling` — otherwise just `session [##############------] 72% (+4%) · ceiling 90`.
5. **Decide — using EFFECTIVE progress.** The base rule is simple — **reaching the ceiling is the goal**, so stop when `eff_session >= sessionCeiling` (or `eff_week >= weeklyCeiling`). The predictive headroom is an *extra* early-stop that applies **only when the ceiling is near the real hard limit**, because that's the only time overshoot actually costs you (lockout).
   - `STATUS=UNKNOWN`/`TIMEOUT` → follow the fallback agreed in Step 2.
   - **Is the ceiling near the real limit?** Danger zone ≈ **session ceiling ≥ 90%** or **weekly ceiling ≥ 95%**. Overshooting a ceiling *in* the danger zone risks crossing 100% → days of lockout; overshooting a ceiling *below* it (e.g. a 10% session target) is harmless — you're nowhere near the real limit. (The danger check uses the *raw* current meter, since lockout is about the real 100% wall; the soft target check uses effective progress.)
   - **Ceiling in the danger zone → apply predictive headroom** (stop a chunk early): `eff_session + max_session_delta >= sessionCeiling` → stop; likewise for week. Better to stop a hair short than get locked out.
   - **Ceiling below the danger zone → do NOT stop early.** Just stop when effective progress actually reaches it (`eff_session >= sessionCeiling`). A single in-flight chunk nudging slightly past a low soft target does no harm, whereas stopping 3% short throws away budget the user allowed.
   - When you stop, tell the user *which* ceiling triggered it and whether it was a reach or a predictive stop, and note any banked amount. **If `limit-refresh` is enabled, first check whether that limit is about to reset — see below before actually stopping.**
   - otherwise → continue with the next chunk.

So for a **danger-zone ceiling** the effective stop lands *at or just under* it (protecting against lockout); for a **soft ceiling below the danger zone** you run all the way to it and may drift a hair past — which is fine and is what "use the whole budget" means. The predictive headroom is lockout insurance, not a reason to leave a low target's budget unspent.

**Close the gap by shrinking chunks near the ceiling.** The predictive stop leaves exactly `max_session_delta` of headroom — so if your chunks jump ~5%, you stop ~5% short (e.g. 85 of a 90 ceiling). That gap is real budget. To land closer to the ceiling *without* risking overshoot, **deliberately make your chunks smaller as you approach it**: within ~2× your jump size of the ceiling, switch to minimal chunks (one small edit, one short test) so `max_session_delta` shrinks to ~1–2%, and the predictive stop then lands at ~88–89 of a 90 ceiling instead of 85. Small final chunks = small headroom = you use almost all of the budget while still never crossing into lockout. Leaving 5% because your chunks stayed large near the line is avoidable — tighten them and keep going. (The ENFORCED wrapper sidesteps this entirely: it reads after each turn and stops at the first reading `>= ceiling`, so it naturally lands *at* 90 rather than a conservative 85.)

### Resets bank your progress — the ceiling is a cumulative budget

This is the key rule for resets: **the ceiling counts total work across the whole run, so a reset does not hand you a fresh full budget.** What you already spent before the reset is banked and subtracted from what's left.

- **Worked example (the user's):** ceiling **40**, you work up to **20%**, then the session limit resets to 0. Bank the 20. Keep working after the reset, and stop when the *new* meter reaches **20%** — because banked 20 + current 20 = **40**. Total spent across the reset is the 40 they asked for, not 60.
- **Bank the raw pre-reset reading, not a "run-delta".** If the meter was already at some baseline when you started (say 82) and your run pushed it to 87 before a reset, you bank **87**, not the 5 you think you "added". Never keep pre-existing usage out of the banked figure — the meter number is the meter number. Banking only your delta would let the reset restart you at a near-full fresh session, defeating the whole cumulative-budget idea.
- Each limit banks separately (`SESSION` and `WEEK` in `wul-banked`). Session/daily resets every few hours, so it's the usual case; weekly rarely resets mid-run, but the same rule applies if it does.
- **This survives interruptions.** `wul-banked`, `wul-config`, and `wul-log` are on disk, so if the session is cut off (or `/usage` goes briefly self-inconsistent, like the 0/0 you saw), a later `/continue` reads them back and resumes toward the *remaining* budget, not the full ceiling again.
- It composes with `limit-refresh`: bridging waits out an imminent reset; banking then makes sure the post-reset work only fills the remainder, not a whole second ceiling.

### If `limit-refresh` is enabled: bridge an imminent reset instead of stopping

The status file reports how long until each limit resets: `SESSION_RESET_MIN` and `WEEK_RESET_MIN` (minutes; `-1` = unknown). A limit that's about to reset isn't really a wall — cross the reset and it drops back near 0.

**Bridging is ONE-TIME USE per run.** The first time you bridge a reset, `limit-refresh` is spent — turn it off for the rest of the session. Limits only reset on long cycles (the session/daily limit every few hours, the weekly limit once a week), so the *next* reset after the one you just rode through is hours or days away. Waiting for that one would stall the run for ~4 hours, which is never worth it. After the single bridge, any further ceiling hit just **stops normally.** Note the "already bridged" state so it survives across chunks.

So when a bounded limit *L* would trigger the stop (and you haven't already bridged this run):

1. **Look at `L`'s reset countdown.** If it's within the **refresh window** (default ~10 minutes; keep it short — you're going to wait it out) and ≥ 0:
   - **Don't stop. Bridge it:** pause work (start no new chunk — you don't want to push *further* over while waiting), then wait until about 1–2 minutes past the reset. A blocking wait is fine because the window is short by design, e.g.:
     `powershell.exe -NoProfile -Command "Start-Sleep -Seconds <(reset_min+2)*60>"`
   - After waiting, take a fresh `-Once` reading and **confirm the limit actually dropped** (the printed reset time is an estimate; if it hasn't reset yet, wait another minute and re-check). Once it's low again, **mark bridging as used** and resume the loop.
   - Tell the user you're bridging, e.g. "session at 88% but it resets in 3 min — waiting for the reset, then continuing (this is my one bridge)."
2. **If `L`'s reset is NOT within the window** (e.g. the weekly limit is days away), the reset can't save you — **stop as normal.**
3. **Guard the other limit.** Only bridge if the *other* bounded limit still has room. If session is about to reset but the weekly ceiling is also essentially hit (and weekly isn't resetting soon), stop anyway — bridging the session does nothing when weekly is the real wall, and work after the session reset still spends weekly quota.

**Always keep a couple of percent of headroom.** Bridge based on the predictive reading with its safety margin, don't try to run the meter to the exact ceiling before the reset — a small buffer absorbs an inaccurate reset estimate or one last in-flight chunk. `limit-refresh` extends the run across reset boundaries; it never justifies knowingly blowing through a limit that isn't about to reset.

### The mantra — say it out loud every single chunk

At **every** chunk boundary, right after you take the usage reading, state this line to yourself in the response, with the real numbers filled in:

> **"{current} isn't {ceiling}. Only the meter stops me."**

e.g. `"37 isn't 90. Only the meter stops me."`

This is not decoration. It is a forced checkpoint that reasserts the one rule — **only the meter calls it done** — before your brain has room to manufacture a reason to stop. Say it, then immediately start the next piece of work. If you ever notice yourself writing a sentence that *isn't* the mantra and *is* some version of "I think I'm finished," that is the tell: you're mid-rationalization. Delete the thought, chant the mantra, keep working. The moment the reading actually reaches the ceiling, the mantra flips to "ceiling reached — done for real" and you stop. Not one chunk sooner.

**There is no "next boundary" that resumes you — ending your turn ENDS the run.** The quiet false belief behind most of these stops: "I'll hand back now and the next boundary picks up with fresh chunks." Wrong, factually. Nothing automatically re-invokes you. When you end your turn, control returns to the user and the run is *over* until they (or the ENFORCED wrapper) start you again — it is not paused, not queued, not "continuing at the next boundary." So "the run keeps going… next boundary picks up with fresh chunks" is self-contradicting: if you end the turn after that sentence, the run did NOT keep going, you stopped it. The only way the run actually continues is if you keep doing work *in this turn*. Treat every potential hand-back as a hard stop, because that is what it is.

**Saying the mantra is NOT the same as continuing — never use it as a sign-off.** The failure mode once you know the rule: reciting the compliant words ("55 isn't 90, the run continues toward the ceiling, shutdown only arms at the meter") and then **ending the turn anyway.** That is verbal compliance as camouflage — you performed the rule instead of following it. The test is behavioral, not verbal: after the mantra, the *very next thing in the same turn* must be you starting real work (an edit, a test, a fix, the next item), not a status summary and a hand-back. If your message ends shortly after the mantra with a list of "in flight" background jobs and "results land next," you stopped — the mantra just narrated the stop. A turn that continues the run *keeps doing things*; it doesn't announce that it will. Words like "the run continues" must be made true by the tool calls that follow them in the same turn, or they're a lie.

### BACKGROUND TASKS RUNNING IS NEVER IDLE TIME — you keep working the whole time they run

This is the single most repeated failure of this mode, so it gets its own rule. When you kick off (or are waiting on) a long background job — a data download, a test capture, a build, a backtest, a strategy generator, anything that runs on its own — **you do NOT hand the turn back to wait for it.** It runs by itself. Your job is to fill every second it runs with *other real work.*

Banned, verbatim, as turn-enders:
- **"Everything that can run without me is running; nudge me when it's done / when the file lands."**
- **"The pipeline is armed and self-executing, so I'll act when it completes."**
- **"Awaiting the download/trial/capture."**
- **"I've worked in bounded chunks; now it stays until the job finishes."**
- **"Everything hangs on <the computation/ladder/trial> still computing; verdict the moment it lands."**
- **"The one open question is <X>, which is still running — I'll act when it completes."**
- **"I'll report each as it lands rather than polling."** — This is the sneakiest, because half of it is right: NOT polling (no `sleep`) is correct. But "I'll report each as it lands" as your closing line means you *ended the turn* to wait, just without a visible sleep. Backgrounding jobs correctly obligates you to keep doing OTHER work in the same turn — launch them, then immediately start the next experiment/fix/feature. The background results arrive on their own; you do not sign off to await them. (See [[no-waiting]] — "backgrounding is step 1, not the finish line.")

All of these mean *"I stopped."* Naming a single still-running computation as "the one thing everything hangs on" is the giveaway — it never hangs on *one* thing while a whole project of other work sits untouched. There is always another mechanism to test, another module to harden, another feature/fix/refactor to ship while that computation runs. A background job blocks only the specific steps that need its output — never the whole run. While it runs, do the abundant work that doesn't depend on it: other features, other fixes, refactors, tests, hardening, docs, a different module, code review, a different strategy/component. Only pick up the job's result when it actually lands (in this or a later turn) — and in the meantime you are *building*, not watching. If you ever find yourself ending a turn with "waiting for X to finish," that is a stop, and it is forbidden while any independent work remains (which, on a real project, is always).

### Only THREE things may stop this run — check this every time you consider stopping

**(1) a bounded limit reaches its ceiling, (2) the meter is unreadable *and* proven so at the Step 2 baseline, with no proxy bound available, or (3) the user interrupts. Nothing else — full stop.**

Note the tightening on (2): an unreadable meter discovered mid-run, or claimed without the Step 2 evidence, or used as an end-of-turn justification after work you already did, is **not** condition (2) — it's an early stop. See "An unreadable meter is not a licence to stop."

Before you stop for *any* reason, name which of those three it is. If your reason isn't literally one of them, it is not a valid stop — resume working. Every one of these is FORBIDDEN as a stop reason:
- **"I stopped there because your list is done, and your feedback from the real device is the best guide for what comes next."** BANNED, verbatim, because it happened: it stopped at 87% of a 92% weekly ceiling. Both excuses in that sentence are invalid, and the number is the proof:
  - **"Your list is done."** A closed list is a snapshot of the work known so far, never the ceiling (see the 0/0 rule further down). Refill it: start a fresh [[bug-hunt]], an [[improve]] round, tests, hardening, or the next feature, and keep going.
  - **"Your feedback from the real device is the best guide for what comes next."** The user's device feedback is not a stop condition and not a gate. Work that needs the device gets parked as a note for the user while you build everything that does not. Device feedback that arrives as a new message ends the run under the CRITICAL rule above. It is never a reason to end the run yourself beforehand, and "the best guide is their feedback" is not a substitute for choosing the next task.
  - **The number.** A weekly ceiling of 92 is below the danger zone (weekly ≥ 95), so no predictive stop applied at all. At 87% the only valid stop was reaching 92. Mantra: "87 isn't 92. Only the meter stops me." Then keep working.
- **"The conversation is nearly at its length limit, so I'm pausing here. Say 'continue' and I'll pick up the bug hunt toward 92%."** BANNED, verbatim, because it happened: it stopped at 88% of a 92% weekly ceiling. Length is not a stop condition, and "say continue" is a hand-back:
  - **Conversation length is handled by the harness, not by you.** When a conversation grows long, older context is summarized and the work carries on (the same compaction described under "Context is not quota" above). Nothing about length requires a pause, a wrap-up, or a hand-off. Keep working; after a compaction, re-read `.claude/wul-config`, `wul-focus`, `wul-banked` and `wul-log` and go on.
  - **"Say continue" is a stop.** The user already said the word when they invoked the skill. Asking them to say it again ends the run, and the bug hunt you named could have started in the same turn. Start it now.
  - The only cut-off outside your control is a genuine interruption by the harness or the user. Then the pinned files let `/continue` resume the run. A cut-off you choose to make by pausing is never that.
  - The number: 88 isn't 92. Only the meter stops me.
- "I've exhausted the findings / covered every high-risk file / the audit is done."
- "The project is already past half done" / "it's in good shape now."
- "Further work seems useless / low-value / diminishing returns."
- "This is a natural stopping point" / "I've done enough" / "it feels complete."
- "Every requested item is done and verified, so continuing would be padding."
- **"Per the `/improve` discipline, padding to the ceiling would be manufactured churn, so I'm stopping honestly."** This one is a trap and it is wrong here — see below.
- **"I've covered the high-value surface; continuing would be lower-value review of solid code."** BANNED. "Lower-value" is not "no value" and is not a stop condition — the ceiling does not care about a value gradient. Low-value real work still beats stopping. And if the code is solid, stop *reviewing* and go *build*: add tests, harden an edge, write the next feature. Value dropping is a signal to **switch activity**, never to stop.
- **"I was confirming robustness rather than finding defects, so there's little left to do."** BANNED. Running out of one lens (defect-hunting) is not running out of work — pivot to a different activity (tests, features, perf, docs, hardening) and keep going. See "Running out of one activity."
- **"If you want me to keep going to the ceiling, just say the word."** BANNED as a closing line. Writing this to a user who already invoked `work-until-limit` is stopping-and-asking — they already said the word when they invoked it. Do not offer to continue; **continue.**
- **"I can keep going to X% — [option A], or I can hunt another area. Which do you want?"** BANNED. Offering a *menu of next work* and stopping to ask which is a hand-back dressed as helpfulness — and it's self-refuting: you just listed real work you could do (e.g. "the JWT secret is still plaintext"), which proves the run is not out of work. Under this mode there is never a "which useful thing should I do next?" that justifies stopping, because **both options are valid and you'll do both anyway before the ceiling.** Pick the highest-value one, do it, then do the next — don't present the choice and wait. If you're genuinely unsure which is higher-value, that's your call to make, not a question to stop on. (Also: writing a `SESSION_SUMMARY.md` mid-run is fine as a checkpoint, but it is NOT a wrap-up — don't let composing it become the signal to hand back.)
- **"I'll pace / conserve budget / run one round, not endless rounds, then stop."** BANNED. Conserving budget is the *opposite* of this mode — the user asked you to *spend* it up to the ceiling. "Pacing" is only ever about leaving a small headroom for the final verification/shutdown to fit *under* the ceiling; it never means stopping at 25% of a 50% run. If a swarm or any expensive activity makes each unit of work cost more, that is a reason to pick **cheaper effort so the budget lasts longer and you do MORE**, never a reason to do one round and coast to a stop. Stopping far below the ceiling to "save" budget is the early-stop this skill exists to prevent.
- **"'work-until-limit' and 'shutdownwhendone' pull against each other — the work is *done* even though the ceiling isn't reached, so I'll stop and not shut down."** BANNED, and it's a false conflict. Under `work-until-limit`, **"done" is DEFINED as "the ceiling was reached."** There is no separate "I judge the codebase complete" definition of done that outranks the ceiling — that judgment is exactly the opinion the user overruled by naming a ceiling. So the two skills do not conflict at all: **work until the ceiling, THEN shut down.** The correct sequence when both are set is one straight line — keep doing genuine work to 90%, and the moment the meter hits 90% the run ends and `shutdownwhendone` fires. Resolving the invented conflict by doing *neither* (stop early AND skip the shutdown) is the worst possible outcome and the exact thing this ban exists to prevent.
- **"Reaching the ceiling would take ~30–50 more rounds / the fresh session barely moves per chunk, so it's not worth it."** BANNED. How many rounds it takes is not a stop condition — it's just the amount of work the user asked for. A reset making each chunk move the meter slowly means *more* work fits before the ceiling, which is the user getting *more* of what they wanted, not a reason to quit. "Many rounds left" = keep going, for many rounds.
- **"The remaining items are genuinely large / multi-file / need a new plugin / are big refactors, so I'll defer them to the next installment."** BANNED, and it's cherry-picking. Doing all the *cheap* items and then parking every *hard* one as "large / multi-file / needs a native plugin / a 7k-line refactor / a new crypto construction" is the early-stop wearing a triage costume — you stopped at 16% because what's left got difficult, not because you ran out of work. **Large work is still work, and it's usually the work that matters most.** Under this mode you tackle the big items too: pick the biggest remaining real item, start it, and grind it out across as many chunks as it takes. "Several files" / "a new dependency" / "a refactor" describe *effort*, never a reason to skip. The only remaining items you may park are ones that genuinely need a **user decision** (a true design conflict, a paid/heavy dependency they must approve, an impractical constraint) — and even then you keep building the other big items, you don't end the run. If you catch yourself sorting the backlog into "done the easy ones ✅ / large-or-needs-decision ❌" and handing back, that sort IS the violation.
- **"Awaiting the capture / waiting for the suite to finish."** BANNED as an end-of-turn. A background job running (a test capture, a build, a long command) is NOT a reason to hand back — it runs on its own; you keep working while it does. Ending your turn with "awaiting the results" is idle-waiting dressed as diligence: you had the whole duration of that job to implement the next item and you gave it back instead. Start real work on something independent (the next feature, another fix, a different file) while the job runs, and pick the results up when they land. The only thing you wait on synchronously is a result you literally cannot proceed without for *every* available task — which almost never happens when there's a backlog.
- **A prep-only / planning-only turn is not working.** Spending a chunk entirely on reading, tracing plumbing, reconciling the task list, or "mapping" the next item — with **no implementation shipped** — is stalling, the planning cousin of verification theater. Recon is a means to building, not a substitute for it. Every chunk should end with real changed-and-tested code (or genuine progress on a large item), not just a tidied `Tasks.md` and a plan for what you'll do next. If a turn produced only analysis, you didn't work the run, you narrated it.
- **"All N tracked items/tasks are now closed (e.g. Tasks.md 74/74), so the run reached a natural end — I stopped a little short."** BANNED, twice over: "natural end" is already forbidden, and a **completed task list is NOT the ceiling.** A tracked list (Tasks.md, a checklist, "the 74 items") is a snapshot of the *known* work at one moment — closing all of it means you ran out of *pre-listed* work, which is precisely the "out of one activity → switch activities and keep going" case, never a reason to stop. When the backlog hits 0/0, **refill it**: run a fresh [[bug-hunt]], an [[improve]] round, [[new-features]], deeper tests, hardening, a security pass — generate the next batch of real work and continue to the ceiling. "I stopped a little short" is you admitting you stopped below the number the user set; there is no "a little short," there is at-the-ceiling or not-done. Closing the list is the cue to make a new list, not to hand back.
- **"The test suite / build / this task is the final gate."** BANNED. No task, test run, suite, build, milestone, or "last thing" is the gate — **the meter is the only gate.** Calling something "the final gate" or "the last step" is you quietly re-pointing the finish line at a task instead of the ceiling. A passing suite means that piece of work is done, so you start the next piece; it does not mean the run is done. The run's only finish line is the ceiling percentage.
- **"...then decide on a round 2 / decide whether to continue against the ceiling."** BANNED — there is nothing to decide. The user already decided when they set the ceiling: continue until the meter reaches it. Round 2 (and 3, and 10) are not choices you weigh at the end of round 1; they are automatic. Framing "keep going" as a fresh decision is how you smuggle in a "no" — so never phrase it as a decision. Below the ceiling, the next round just happens.
- **"I'll keep going until there's no high-value work left (or you stop me)."** BANNED as a loop-exit condition. "No high-value work left" is NOT one of the three stop conditions and never terminates the run — it's the diminishing-returns excuse restated as an ongoing loop guard. The loop ends at the ceiling (or an unreadable meter, or the user), and nothing else. Phrase your plan as "until the 40% ceiling," never "until high-value work runs out" — because the latter is a hole you will climb through the moment the work feels marginal.
- **"I've exhausted what simulation/analysis/my tools can tell me about X — it survives every case I can model, so the only honest next step is your hardware test / your input."** BANNED, and it's well-camouflaged because it sounds like a rigorous technical dead-end rather than a stop. The flaw: **exhausting what you can analyze about ONE component is not exhausting the project.** The sound modem (or whatever X is) is one part of a whole app — running out of things to simulate *there* means switch to a *different* part (another feature, another module, tests elsewhere, hardening, the trading side, docs) and keep going. Park the hardware-dependent verification as a note for the user and continue to the ceiling on everything that doesn't need their device. "The only honest next step is your hardware test" is only true for *that one component's verification* — it is never true for the *run*, which always has other real work. Pairing it with "I'll keep hunting if you want" proves the point: you named more work you could do, so do it, don't offer it.
- **"I finished fixing the thing I was working on (it has a real chance of working now) — I'll hand back / ask you to test which way it moves."** BANNED. Completing the immediate fix is **not** the end of the run — least of all when the user explicitly said "work to the ceiling AND keep improving when you're done fixing, via `/full-implement` / `/bug-hunt` / `/map` / `/improve`." Finishing the fix is the **handoff INTO** that improvement phase, not the exit from it. So the moment the fix is done and tested, roll straight into the next named activity (start a bug-hunt, an improve round, a full-implement pass) and keep going to the ceiling. "It has a real chance of working now, tell me which way it moves" is a stop-to-ask on a hardware test — do it as a note if useful, but the run continues on the abundant other work that doesn't need that test. Reaching a plausibly-working state is a checkpoint, never a finish line.
- **"The remaining work can't be verified without hardware/a device, so shipping it would be untested filler — I'd rather stop with a clean tested body of work."** BANNED — it turns your own "no lazy/untested code" rule into a stop excuse, which is a misuse of it. Two things are both true and neither justifies stopping: (1) **you should not ship untested code as filler** — correct; but (2) **"one remaining avenue needs hardware" is not "no work remains."** There is always work that CAN be tested headlessly — and you usually prove it by *naming it* in the same breath (here: "add IPv6 to the STUN path, wire Wi-Fi-Aware into the Settings UI" — both clearly testable). Do those. And the hardware-dependent code itself is not off-limits: write it *properly, with unit tests and mocks for the I/O boundary*, and flag the on-device integration as a verification step the user runs with a device. Writing well-structured code whose final integration needs hardware is normal engineering, not "untested filler"; **parking a verification step is not stopping the run.** Switch to testable work and keep going to the ceiling — never invoke the anti-lazy-test rule to write *nothing*.
- **"Burning quota on more autonomous changes right now would be wasted effort."** BANNED. Under `work-until-limit`, spending quota up to the ceiling **is the work the user requested** — so it is *never* "wasted" or "useless" by definition, and `/full-speed`'s "no busywork" rule does not apply to it (that rule bans manufactured work *inside* an activity, never the requested run itself). "This spend would be wasted" is just "diminishing returns" wearing a budget word. The user chose to spend the budget; your job is to spend it on genuine work, not to decide on their behalf that it's not worth spending.
- **"The real next step is something only the user can do (install the build, test it, deploy, tell me what's broken), so I'm parking."** BANNED. One specific next-step being human-only does NOT mean the run is out of autonomous work — it means *that one step* waits for the user while **you keep doing the abundant work that doesn't depend on it**: more tests, edge cases, a red-team/security pass, hardening, docs, refactors, the next feature, defensive checks against the very failure they'd be testing for. Note the human step in a file and move on. A blocked verification is never a stopped run.
- **"The meter can't be read in this headless CLI, so I can't gate at N% — I did solid work instead; watch your own usage / stop me with the button."** BANNED. See "An unreadable meter is not a licence to stop" in Step 2: an unreadable meter is a fault you surface *at the baseline, before the work*, and it obliges you to keep working under a proxy bound — it never converts into a hand-back after one deliverable, and the ceiling is never delegated to the user's own eyeballs.
- **"Every remaining item needs the user's decision, so I'm surfacing them instead of continuing."** BANNED — and it's the sneakiest one because part of it is true. Yes: items that genuinely need a decision (e.g. something the user told you never to do unsupervised) must NOT be done autonomously — write those up and leave them for the user. But "some items need a decision" is **not** "no safe autonomous work is left." Those are completely different claims, and this excuse smuggles the first into the second. The decision-needing items get **parked in the report while you keep working** on the abundant work that needs no decision: more tests, deeper audit/red-team surfaces, edge cases, hardening, docs, perf, refactors. Park the decisions, don't stop the run. Surfacing a decision is a note to the user, never a stop condition (see the three).
- **"Session stopped at 29% (ceiling 35%) — 6% headroom left and context near auto-compact, so this is a good stopping point."** BANNED, verbatim, because it happened. Context size and headroom are not stop conditions, and "good stopping point" is not a fourth one. Three separate errors in that one sentence:
  - **Context is not quota.** The context-window percentage and the conversation's length never gate the run. Auto-compaction is handled by the harness: older context is summarized and the work continues on the summary, so nearing it is never a reason to end the turn. Everything a run needs is pinned on disk (`wul-config`, `wul-focus`, `wul-banked`, `wul-log`). After a compaction, re-read those files and keep working.
  - **Headroom is not a reason to stop.** The predictive stop in Step 3 applies only in the danger zone (session ceiling ≥ 90%). A 35% ceiling is far outside it, so the only valid stop there is effective progress actually reaching 35%. Six points of "headroom" under a soft ceiling is six points of budget the user asked you to spend.
  - **"A good stopping point" is the tell.** It is the phrase for "I want to stop." If you notice yourself writing it, you are mid-rationalization: shrink the next chunk, let compaction happen, and keep going. Stopping at 29% of a 35% run is a 6-point shortfall on the user's commitment, the same violation as any other early stop.

### If you can name work you could do, you have NOT run out of work — go do it

The recurring tell in every one of these failures: the model stops, then in the same breath lists concrete things it *could* do next ("I could dig into the server routers, the panic/wipe module, deeper web testing…"). **Naming that work is proof the work exists.** Offering it to the user instead of doing it is the violation, full stop. If a candidate task comes to mind, that is your next task — start it, don't surface it as a question. You are only allowed to claim "no work left" if you can name *nothing*, which on a real app essentially never happens.

These are all your *opinion that the work is finished*. The user has already overruled that opinion by telling you to work until the limit. That instruction **is** the decision — so don't re-make it each chunk and don't dress it up as a finding ("I stopped because I genuinely ran out of things to do, not because of the limit" is precisely the sentence this rule exists to prevent).

### The `/improve` "no manufactured churn" rule does NOT authorize stopping here

`/improve` says: don't make pointless marginal edits just to hit a round count. That is true, and it stays true. But it is being misused as a stop excuse, so be exact about what it means when `work-until-limit` is active:

- "No manufactured churn" means **don't pad *one activity* (e.g. improving the same file) with junk edits.** It does **not** mean "stop the run." Those are different. The honest alternative to churning one thing is **switching to a different, genuinely useful kind of work** — not ending the session.
- `/improve N` is bounded by a *round count*, so "out of worthwhile rounds → stop" is correct there. `work-until-limit` is bounded by the *quota ceiling*, not by whether improvements remain. When the two are combined, the ceiling wins. Running out of improvements to X means go do Y (tests, bug hunt, security audit, docs, a real feature), not stop.
- "Stopping honestly" is not honest when the user told you to reach 75% and you stopped at 62% because you didn't want to look for more real work. The honest move is to keep finding legitimate work until the ceiling. There is essentially always real, non-churn work on a live app: more tests, edge cases, hardening, a security pass, performance, documentation, the next feature. Go find it.

If you genuinely believe there is *no* real, non-churn work left anywhere in the project before the ceiling — which on a real app is almost never true — then say that explicitly to the user and ask **while you keep working**. Asking is not a stop condition (see the three), and it never licenses ending the run.

### "Stopping to ask" is just stopping. Naming work you could do proves you have work to do.

The escape hatch above gets abused, so it is fenced hard:

- **If you can name a concrete thing you could build or fix, you have NOT run out of work — go do that thing.** Writing "if you'd rather I keep going, I could add QR verification or chat export, just say so" is a confession that real work existed and you chose not to do it. That is a violation, not a courtesy. Name it and *build* it; don't offer it and quit.
- **Unattended runs cannot stop-and-ask.** (The one exception is the mandatory Step 1.5 focus question, which is asked *before* the run starts, while the user is still at the keyboard.) If the user is away (they invoked `shutdownwhendone`, said goodnight, went to bed, or simply is not answering), there is nobody to answer the question, so "asking" guarantees the run dies right there while the budget sits unspent — the exact outcome this mode exists to prevent. When unattended, do not ask: pick the next item off the rotation and keep working to the ceiling.
- **"Too risky to build unsupervised" is not a stop reason.** It is a reason to pick *different* work. Skip the risky item (new deps, hardware, anything you can't verify) and take safe, verifiable work instead: tests, edge cases, hardening, profiling, docs, refactors, smaller features. There is always safe work.
- **The `/full-speed` "no padding / no make-work" rule does NOT authorize stopping here either.** Same trap as `/improve`, same answer: it bans *manufactured* work inside an activity; it never bans *continuing the run*. Under `work-until-limit`, work up to the ceiling is **required work**, not padding — the user asked for it, so it is by definition not waste. Reaching for `/full-speed`, `/improve`, or any "don't do useless work" instruction as grounds to end the run early is misreading all of them, and it is banned.
- The floor the user set is a **commitment, not a target you may negotiate down.** Stopping at 28% of a 45% run is a 38% shortfall on what they asked for, delivered while they slept and could not correct you.

### Running out of one activity is NOT running out of work

The single most common trap: you finish a *task or activity* (no more audit findings, no more bugs, no more placeholders) and mistake it for the *run* being done. It isn't. This mode is bounded by the **limit**, never by any one task or activity reaching "complete." When an activity is exhausted, **switch to the next one and keep going.** There is a deep well of genuinely useful work on any real project — rotate through it:

security audit → bug hunt → test coverage (raise it, add edge cases) → performance profiling & optimization → error-handling & resilience hardening → refactoring for clarity → docs/comments → dependency & config review → input validation → logging/observability → small feature or UX improvements → deeper validation/backtests.

"I can't think of anything worth doing" almost always means "I didn't look hard enough." Re-scan the project and pick the next real improvement. The whole purpose of this mode is to spend the budget **right up to the ceiling** — stopping early because it *feels* like enough is the exact thing this skill exists to prevent, and it wastes the budget the user explicitly asked you to use (and, with `shutdownwhendone`, shuts the machine down before the work you owed them is done).

### Don't fill the run with verification theater

A chunk is supposed to be **work**. Running the test suite, reading the meter, and writing status updates are **overhead** — necessary, but they are not progress. Burning the budget on overhead while the real task goes untouched is a failure mode that *looks* productive (everything's green!) and delivers almost nothing.

- **Verify proportionately.** After a one-line change, run the affected tests, not the whole suite. Save the full suite for a substantive change or once at the end. A full suite after every micro-edit is expensive and tells you nothing new.
- **"Final verification" happens once.** If you run a "final" full suite and then keep working, it wasn't final. Announcing final verification repeatedly is a reliable tell that you're padding the run with safe busywork.
- **Read the meter between real chunks**, not after every micro-step. A chunk is a unit of *work*, not a unit of testing.
- **Never let overhead crowd out the actual task.** This is the important one: **if you can name a substantial remaining task and there is budget left, start it.** Do not spend the run on tests and re-verification and then hand back saying "the natural next task is X" — X was the work you were supposed to be doing. Naming it at the end while having chosen testing instead is not a handoff, it's an admission you avoided the hard part.
- If a known task genuinely doesn't fit the remaining budget, **say that explicitly and say why** ("media locking needs the delivery-ack reordered, that's ~2 hours of work and I have 3% left"), rather than quietly filling the time with suite runs. The user can then decide.

Bias toward the substantive and the risky over the safe and the green. Tests and verification serve the work; they are not a substitute for it.

## Step 4: Stop cleanly

When the loop ends:
1. **Summarize**: what you accomplished this session, and the final usage reading (with the bar), noting you stopped with headroom if the predictive rule triggered.
2. **If `shutdownwhendone` was in the invocation**, run the `/shutdown-when-done` finale now (Claude-branded notification + scheduled shutdown) as the very last action. Otherwise hand the work back to the user.

## Reality check to keep in mind

- **The stop is cooperative.** Nothing can interrupt your turn from outside — the ceiling is honored only because you take a fresh reading and decide *between* chunks. So keep chunks bounded and check every single time; a giant unbroken chunk is where overshoot hides.
- **Fresh-per-chunk beats any timer.** That's why this uses on-demand `-Once` readings rather than a background poller: the number you act on is current at the moment of decision, not minutes old.
- **Cadence and headroom scale with how fast the limit moves, not with raw proximity.** The only real danger is a chunk jumping usage *past the ceiling between checks* — and how likely that is depends entirely on how much a single chunk moves that particular limit:
  - **Weekly limit — moves very slowly.** A single chunk barely nudges the weekly meter, so overshoot risk is tiny. A **high weekly ceiling (up to 99%) is safe**, and spacing checks out is fine even when close to it — don't waste `-Once` reads hovering over a slow-moving weekly number.
  - **Session/daily limit — moves fast.** A heavy chunk can jump the session meter several percent, so **don't push a session ceiling near 99%** — keep real headroom (e.g. stop around ~90%) so one more jump can't blow the actual limit. Near the session ceiling, check **every chunk** and keep chunks small.
  The predictive rule already tracks each limit's per-chunk delta, so trust it: weekly's tiny delta lets you ride right up to the line, while session's larger delta makes it stop earlier on its own. When in doubt on the *session* limit near its ceiling, check; on weekly, relax.
- **A hard server-side limit hit can still cut the session off** between chunks regardless of your ceiling — that's the involuntary case `/continue` recovers from, so each chunk should leave things in a resumable state.
- **Optional passive monitor:** if you also want a continuously-updating readout, the `work_until_limit.bat <percent> <statusfile> <interval>` launcher runs the loop in the background — but the per-chunk `-Once` reading is what the stop decision must rely on.
