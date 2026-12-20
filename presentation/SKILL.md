---
name: presentation
description: Build a striking talk as one offline HTML file - real 3D models that assemble from pixels, a different pixel transition for every slide (the old slide can turn into the next slide's model), photos as pixel reliefs, presenter view with timer, speaker notes, index cards, slide strip and PDF print. Finds free CC0 / CC BY models online with subagents, credits them on a sources slide, then checks layout, speed and transitions frame by frame. Use whenever the user invokes /presentation or asks for a presentation, slides, a deck, a talk, a pitch, a school or company presentation, "Präsentation", "Referat", "Vortrag" or "Folien", and also when they want to change a deck built with this skill. If they explicitly need a PowerPoint file (.pptx) or Google Slides, use the fitting skill for that instead.
---

# Presentation

Builds a deck that people remember: one idea per slide, a real object to look at, motion that carries the story from slide to slide. The result is a single HTML file that opens with a double click, without internet.

The engine, the tools and a starter deck are bundled. They come from a real deck that went through ten revision rounds, so most mistakes are already solved in code. Spend the effort on story, objects and polish, not on rebuilding the machinery.

## What it needs

Python 3.10+ with `pillow` and `playwright`, plus Chrome or Edge. For heavy models also `numpy`, `DracoPy` and `fast-simplification`. Run the tools with `python -I`.

## Workflow

### 1. Understand the talk

Read what is already there: the brief, the website of the company, earlier files. Then settle these points, and ask only for what you cannot find out or sensibly assume. One round of questions at most, with the question tool if there is one:

- audience, occasion, language, planned minutes (default: goal 7, limit 10)
- name of the speaker, logo and brand colour
- what must stay confidential

Confidentiality is the point that hurts when it goes wrong. For anything from a workplace: no customer names, IP addresses, host names, serial numbers or internal details, unless the user clears them. Put known names into `forbidden` in `deck.json`; the check searches for them and they are never written into the deck.

### 2. Storyline first

Write the list of slides before any code: title, the one sentence the audience should remember, the object that shows it, seconds. Typical: title, context, overview, 4 to 6 content slides, outlook or lessons, thank you, sources. Aim for 30 to 50 seconds per content slide; the notes hold the spoken text, about 120 words per minute.

Choose objects that belong to the story and can *do* something that explains the point: a laptop that gets its inventory sticker, a phone that dials, a van that drives off to the customer. An object that only stands there is decoration. Not every slide needs a model. Four to seven models in a twelve-slide deck is plenty, and an icon grid, a route or a record between them gives rest.

### 3. Create the project

```bash
python -I <skill>/scripts/new_deck.py <folder> --title "..." --name "Sam" --lang de --minutes 7 --bg "#0F1512" --accent "#4CAF50"
```

| File | Purpose |
|---|---|
| `deck.json` | title, language, speaker, minutes, theme, fonts, picture options, forbidden words |
| `slides.html` | the slides with notes and card points |
| `slides.css` | styles of this deck |
| `scenes.js` | 3D scenes |
| `assets/images`, `assets/models` | pictures and prepared models, embedded when a slide uses them |
| `sources/`, `sources.json` | originals and credits |
| `tools/`, `engine/` | copied in, so the project stays editable without the skill |

Take the colours from the brand or the topic. `bg`, `text` and `accent` are enough, the rest is derived. Very dark, slightly tinted backgrounds suit the effects best. Put the project under git early; revision rounds need a way back.

### 4. Find the models (subagents)

Read `references/sourcing.md`. In short: one subagent per object, in parallel, each returns its best two candidates with licence and a rendered preview. You choose from the pictures, not from the descriptions. Do not model objects yourself unless the user wants that; found models look better. Say in one line what gets downloaded and from where.

### 5. Write slides and scenes

Read `references/slides.md` for components, effects and transitions, and `references/scenes.md` before the first 3D scene. Replace every starter text and delete starter slides, the sample headset and its credit if they are not used.

```bash
python -I tools/snapshots.py      # builds, photographs every slide, builds again
python -I tools/check.py          # layout, offline, credits, speed, revisits, swipe, presenter, print
```

**Run `snapshots.py` after every change to a slide.** Transitions fly pictures of the slides, so with old pictures the previous version flashes up. For quick looks while writing, `python -I tools/build.py` is enough.

Then look at `check/slides.png` yourself. The script finds overlaps and missing models, not ugly ones. For every 3D scene, film its action and look at the frames before calling it done; small previews hide parts that pass through each other or leave the picture:

```bash
python -I tools/record.py --scene 5      # 12 large frames over the whole action -> check/scene_05.jpg
```

### 6. Check the motion

Read `references/qa.md`. Record the transitions with `tools/record.py`, look at the sheets, fix, record again. For an important talk, or when the user complains about hitches, let subagents review the sheets slide by slide.

### 7. Hand over

Give the user the file and, briefly: keys (`F` fullscreen, `P` presenter view, `N` notes, `K` index cards), planned time, what they still have to fill in, and which models are credited. Mention anything you could not verify.

## Revision rounds

Feedback usually arrives as "slide 6 is boring" or "that jumps". Change only what the feedback touches, then run snapshots and checks and look at the neighbours of the changed slide too, because transitions connect them. When something is reported as broken, reproduce it first (record it, or click the same path), fix the cause, and show that the same test now passes. Never report an animation as fixed from the code alone.

## Principles

- **One idea per slide.** Under 40 words, nothing below 24 px on the 1920 x 1080 stage, body text 34 px and up. Everything else belongs into the notes.
- **The object builds itself, then acts, then rests.** Build-up under two seconds, one meaningful action, then calm, so that people listen to the speaker again.
- **Vary the effects.** No two neighbouring slides with the same transition or build-up mode. The title keeps the pixel text, not every headline.
- **Nothing generic.** No card grids, gradients, glow, stock phrases or fake app screens. Hairlines, strong type, one accent colour, real examples.
- **Plain words.** Short sentences in the language of the audience, the way the speaker talks. No filler, no claims the speaker cannot explain.
- **No recognisable strangers** in pictures, no third-party logos on models, every source credited on the last slide.
- **Motion starts with the key press** and nothing may hitch. A simple effect that runs smoothly beats a grand one that stutters.

## References

- `references/slides.md`: markup, components, text effects, transitions and morphs, pictures, theme
- `references/scenes.md`: 3D scene API, build-up modes, recipes (screens, moving parts, vehicles with smoke), pitfalls
- `references/sourcing.md`: finding and preparing models and photos, licences, subagent briefs
- `references/qa.md`: recording and judging transitions, subagent review, performance lessons, known false alarms
