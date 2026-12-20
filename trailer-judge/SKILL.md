---
name: trailer-judge
description: Judge a product trailer together with its owner, window by window. Splits the video into numbered 5-second windows (0-5 s, 5-10 s, ...), shows each one as a badge with its frames and a looping clip, and asks the owner about EVERY window with the AskUserQuestion tool - "Keep it", "Throw it" or "Replace it" (with a clip the owner makes) - then re-cuts the trailer from exactly those answers and offers the next round. The owner makes every decision; Claude never keeps, throws or replaces a window on its own. Use whenever the user invokes /trailer-judge or says "judge the trailer", "go through the trailer clip by clip", "keep or throw", "review the trailer 5 seconds at a time", "which parts of the trailer are bad", "let me decide what stays in the trailer", or wants to swap a part of a trailer for their own clip. Pairs with /trailer (which builds the film).
---

# Trailer judge

The owner decides what stays in the trailer. This skill is the table they decide at: it cuts the film into small numbered
windows, puts each one in front of them, asks one clear question per window, and then cuts exactly what they chose.

**The decisions belong to the owner, all of them.** Claude does not pre-mark windows, does not "keep the obviously good ones",
and does not throw anything because it looks weak. Claude's job is to show each window well, describe it in one honest line
(including a problem it can see, like a clipped part or unreadable text, so the owner can judge), ask, and record the answer.
`judge.py cut` refuses to run while any window has no answer, so nothing can slip through undecided.

## 0. Is there a trailer?

Find the video (ask only if there are several candidates). If there is **no trailer yet**, say so plainly and offer two ways in:
build a first cut with the /trailer skill, or judge a **folder of clips** the owner already has (each clip becomes one window).

## 1. Split into windows

```bash
python ~/.claude/skills/trailer-judge/scripts/judge.py split <trailer.mp4 | clip_folder> --len 5
```

Default 5 s windows (the owner can ask for 3 or 10). Writes `<name>_judge/` next to the video: `windows/w01.mp4 ...` (one clip
per window), `strips/w01.png ...` (4 frames with a red badge "1 · 0:00–0:05"), `state.json` (all decisions) and `review.html`
(every window as a card: badge, looping clip, frame strip, its decision).

## 2. Show, then ask - in order, up to 4 windows per question round

1. Open `review.html` in the browser pane (`preview_start` with its `file:///` url) so the owner can play every window.
2. Look at the strips of the next windows yourself (Read the PNGs) and write one plain line per window: what happens in it.
3. Send the **video clips** (`windows/wNN.mp4`) of exactly the windows you are asking about (SendUserFile, display
   "render"), so the question and the clips arrive together. Never send the strip images to the owner: they judge
   motion, sound and timing, so they must see the video ("give me the trailer as a video, not as images"). The strips
   are only for your own one-line description.
4. Ask with **AskUserQuestion**, one question per window, windows in order (1-4, then 5-8, ...):
   - `header`: the badge, e.g. `#3 0:10-0:15` (12 characters max)
   - `question`: `Window 3 (0:10–0:15): <your one-line description>. What should happen to it?`
   - `options`, in this order:
     - **Keep it** - "stays in the trailer as it is"
     - **Throw it** - "cut out, the next window follows directly"
     - **Replace it** - "I make another clip for this spot"
     - **Remake it** - "same shot, improved: fix what is wrong (UI, clipping, models, font), keep the idea"
   - The tool adds "Other" by itself: the owner types notes there ("keep but trim the first second", "too slow"). Record the
     note and ask a short follow-up question if the note needs a decision.

Don't recommend an option and don't order the options by your taste: the same three, in the same order, every time, so the
owner's answer is theirs.

## 3. Record every answer

```bash
python judge.py decide <dir> 3 keep
python judge.py decide <dir> 4 throw --note "repeated shot"
python judge.py decide <dir> 5 replace --clip "C:/path/owner_clip.mp4"    # owner gave the clip
python judge.py decide <dir> 5 pending                                    # owner will make it later
python judge.py decide <dir> 6 remake --note "UI messy, clips through the board"   # Claude improves the same shot
python judge.py status <dir>
```

For "Replace it", ask for the clip's path (or whether it's still to be made: then `pending`). `review.html` updates after every
decision, so the owner can watch the plan fill in.

## 4. Cut - only when every window has the owner's answer

```bash
python judge.py cut <dir>                       # per-window sound
python judge.py cut <dir> --bed score.wav       # one continuous soundtrack under the new edit
python judge.py cut <dir> --fit full            # replacement clips play at their full length (default: trimmed to the window)
```

The cut refuses while windows are unanswered, replacement clips are still `pending`, or `remake` windows have no improved clip yet (record it with `decide N replace --clip <remade.mp4>`): tell the owner which windows are waiting,
and stop there. Replacement clips are scaled and padded to the trailer's size and frame rate. Thrown windows are simply gone.

Then send the new cut (`trailer_round1.mp4`) and offer **round 2**: split the new cut and judge it again the same way. Every
round's cut is listed in `state.json` (`cuts`), so an earlier round can always be gone back to.

## Good to know

- Chopping a music score into 5 s windows can leave jumps at the cuts. If the trailer has one continuous score, offer `--bed`
  with the music file, or a re-score with /trailer after the owner's edit is settled.
- 5 s windows are a grid, not shots: a window can hold two shots. If the owner wants a cut at a shot boundary, re-split with
  another `--len`, or judge a folder of single-shot clips instead.
- Never render new material on your own; replacement clips come from the owner.
