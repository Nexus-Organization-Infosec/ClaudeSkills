# Checking the motion

Contents: recording · reading the sheets · review by subagents · causes and cures · performance · false alarms

## Recording

```bash
python -I tools/record.py                  # forwards, every slide
python -I tools/record.py --mode fast      # second key press after 450 ms
python -I tools/record.py --mode back
python -I tools/record.py --mode early     # leaves each slide 2 s after entering, while parts are still missing
```

About 15 seconds per slide. Each run leaves a sheet of 24 frames with timestamps and a JSON with first visible motion, jumps, freezes and long frames in `check/transitions/`. Record alone, with nothing else running: other load looks like stutter in the deck.

Check all four modes. Talks go forwards, but the speaker jumps back for questions and clicks twice when nervous, and that is where most faults hide.

## Reading the sheets

Good looks like this:

- -40 ms and 20 ms look the same. Any difference is a jump: the stored picture does not match the live slide.
- Something moves at 60 to 110 ms.
- The new headline appears only when the old one is gone from that spot.
- The model is complete at about 1.0 to 2.0 s, the last text at about 1.5 s.
- Lines, tables and drawings come together with the text, not before.
- In `early`, nothing that had not appeared yet flashes up at 20 to 110 ms.
- In `fast`, tiles keep flying at 450 to 600 ms instead of vanishing.

## Review by subagents

For a deck that matters, let agents read the sheets. They see details after the tenth round that you have stopped seeing. Scale with the request: usually one reviewer per two or three slides plus one verifier; only if the user asks for a big audit, several reviewers per slide with different lenses (start of the change, collisions of old and new, model build-up, lines and labels, timing of the texts, going back, fast clicking, end state). If the user asked for a large number of agents and a workflow tool exists, run it as a pipeline: reviewers, then a verifier per slide.

Brief for a reviewer:

```
You review slide changes of a presentation from frame sheets. Read-only, change nothing.
Sheets: <path>/forward_05.jpg, back_05.jpg, fast_05.jpg, measurements in the .json files next to them. Slide source: slides.html (section 5), scenes.js.
Intended: <transition name, what the model does, when it should be complete>.
Report only faults a spectator would notice: jumps, freezes, late or early elements, old and new text on top of each other, missing parts, parts leaving the picture.
For each: file, the two timestamps that show it, what is visible in both, severity 1 to 3, likely cause.
Do not report the effect itself as a fault. If the slide is fine, say so.
```

Brief for the verifier: give it the findings and the same files, and ask it to refute each one by looking at the named frames. Expect about half to fall away.

The agents judge a recording, not the current file. Compare every confirmed finding with the present state before changing anything, fix the cause rather than adopting proposed code blindly, and record again. Before and after of the same numbers (first motion, jumps, freezes) is the proof.

## Causes and cures

| Symptom | Cause | Cure |
|---|---|---|
| old version flashes up at the start | slide pictures outdated | `snapshots.py` |
| number or status jumps when leaving early | text changes during the slide | `data-live` |
| lines or tables stand there before the text | no entrance | `data-late` |
| headline collides with the old one | own animation ignores the wait | `var(--late,0ms)` in the delay |
| headline arrives late | `data-intro` too long, high `--d` | 1000 to 1400 ms, lower `--d` |
| model complete too late | `dur` + `fly` too long | see scenes.md, under 2 s |
| hitch in the middle of an action | large canvas texture redrawn every frame, or `busy` too small | redraw only on change, set `busy` |
| model missing after coming back | own materials or objects cached outside `build` | create them inside `build` |
| moiré stripes in a relief | finer than the screen | the engine adapts it; do not force `columns` |
| part flies out of the picture | movement in the wrong coordinate system | see "Moving one part" in scenes.md |

## Performance

The engine already does the following. Keep it that way when changing it:

- One WebGL canvas for all models, constant size. Resizing a canvas cost up to 650 ms on integrated graphics.
- Models, shaders and morphs are prepared behind a progress bar at the start (1 to 2 s). During a transition nothing is built.
- Browsers allow only a limited number of WebGL contexts, so reliefs exist only for neighbouring slides.
- If a machine cannot keep up, the 3D resolution drops a little instead of the frame rate.

Laptops with two graphics chips usually run the browser on the slow one. The recording uses whatever Chrome picks; do not force the fast chip and then call it smooth. Tell the user to keep the laptop plugged in during the talk.

## False alarms

- A single gap of about 255 ms without new frames is the recorder (Chrome stops sending frames once when a page calms down). `record.py` ignores it.
- Calm after everything has arrived is wanted, not a freeze.
- Intended flicker, for example a dying screen, is listed as a series of jumps.
- `check.py` may report a model as incomplete after a revisit when the scene drives it out of the picture on purpose.
- Frames of 50 to 90 ms during the check, while other programs run: repeat alone before searching for a cause.
