---
name: continue-after-reset
description: Hard-stop-and-resume rule for long autonomous runs (pairs with work-until-limit). Once the run's ceiling (e.g. 85 %) is reached, the run may keep going up to a HARD STOP of 90 % (session/5-hour limit) with no issue, but at 90 % it stops all token-spending work, writes a checkpoint, and launches a one-shot timer that resumes the run with /continue a few minutes after the usage limit resets. Use whenever the user invokes /continue-after-reset, says "go to 90 then hard stop and continue after the reset", "set a timer to continue after the limit resets", or asks to pass this rule to other sessions.
---

# Continue after reset

A rule set for long runs (usually a `/work-until-limit` run). It changes what happens at the ceiling:

| usage (5-hour / session window) | what to do |
|---|---|
| below the run's ceiling (e.g. 85 %) | normal work-until-limit behaviour: keep working, never stop early |
| ceiling reached, below **90 %** | **keep going, no issue.** Finish the current chunk and the next ones; prefer chunks that end in a saved, verified state |
| **90 % or more** | **HARD STOP.** No new edits, renders, agents or long tool chains. Do the stop sequence below, then end the turn |

The 90 % number is the default; if the user names another hard stop ("hard stop at 92"), use theirs. Never go past it: a run that hits 100 % mid-edit loses work and blocks every other session on the account.

The weekly limit works the same way if a weekly ceiling was set: at 90 % weekly, hard stop and schedule the timer for the weekly reset instead.

## Reading the meter

Inside the Claude desktop app use `mcp__ccd_session_mgmt__get_usage` (load it with ToolSearch `select:mcp__ccd_session_mgmt__get_usage`). SESSION = `percentUsed` of the `5-hour limit` window; its `resetsAt` (UTC) is the reset time. Take a reading after every chunk. Write the hard stop into the run's pinned config so it can't drift:

```bash
printf 'SESSION=%s\nWEEKLY=%s\nHARD=90\n' <ceiling> <weekly-or-0> > .claude/wul-config
```

## Stop sequence at the hard stop

1. **Finish or park the current step safely.** Don't leave a half-applied edit: either complete the edit you are in, or revert it to the last good backup. Background jobs that cost no tokens (a router, a render, a compile) may keep running; note their task IDs and log files.
2. **Write the checkpoint** to `.claude/pause-state.md` (top of file): time, usage reading, what is done, what is running in the background (log paths), and the exact next steps with commands. The resumed run reads only this file and the pinned config, so make it complete.
3. **Launch the resume timer** (one-shot) with `CronCreate` (load it with ToolSearch `select:CronCreate`):
   - time = the binding window's `resetsAt` converted to **local** time, **plus 3-5 minutes** (the meter needs a moment to show the reset). Pick an off-minute, not :00 or :30.
   - `cron` = `"<min> <hour> <day-of-month> <month> *"`, `recurring: false`.
   - `prompt` = `/continue - the usage limit has reset. Resume the run: read .claude/pause-state.md, .claude/wul-config and .claude/wul-focus, take a fresh get_usage baseline, then keep working under the same rules (ceiling, hard stop 90 %, continue-after-reset).`
   - Confirm with `CronList` and tell the user the actual next-run time it reports.
4. **Tell the user in one short paragraph:** the reading, "hard stop at 90 %", what is still running in the background, and when the timer fires.
5. End the turn. No more tool calls that spend tokens.

## Limits of the timer (say these when relevant)

- `CronCreate` jobs are **session-only**: if the app or the session is closed, the timer is gone. Fires only while the session is idle (not mid-turn).
- If the session must survive an app restart, offer a desktop scheduled task instead (`mcp__scheduled-tasks__create_scheduled_task`), which persists but starts its own run, and point it at the same checkpoint.
- If the *weekly* limit is also nearly used up (≥ 95 %), a 5-hour reset does not help: schedule for the weekly reset, or ask the user.

## When the timer fires

The `/continue` prompt runs the [[continue]] skill: read the checkpoint, take a fresh baseline reading, and resume the same run with the same ceiling and hard stop. If the meter still shows ≥ 90 % (the reset has not landed yet), schedule the timer again 10 minutes later instead of working.

## Passing it to other sessions

To give this rule to another session, send it: "Use the continue-after-reset skill (C:\Users\Flo\.claude\skills\continue-after-reset\SKILL.md): ceiling as before, keep going to 90 %, hard stop at 90 %, then CronCreate a one-shot /continue timer for the reset." A session that started before the skill existed may not list it yet; it can read the file directly.
