---
name: concept
description: Show design concepts the way this user wants to pick them. Stage 1 (nothing chosen yet) = ONE HTML page with N numbered 2D variants drawn to scale (front view + top/left/right edge views, same hardware on all, Hold/Feel/Plus/Minus notes, thumb-reach and size-reference toggles, click-to-mark), then ask for the number. Stage 2 (a variant is already chosen) = a rotatable three.js page comparing options A-D of THAT variant side by side (ALL/A/B/C/D, front/back/side/top views, side-profile row, phone for scale, plain-language "feels like / in the hand / good / bad" cards), then ask for the letter. Use whenever the user invokes /concept or says "show me concepts", "give me variants", "render me N options", "show me the differences", "I don't know what they mean, show me", or a design needs a look/shape decision before modelling. Pairs with /3d and /exploded.
---

# Concept

The user decides by **looking**, not by reading jargon. Two stages. Pick the stage from the conversation:

| Situation | Stage | Deliverable | Template |
|---|---|---|---|
| Nothing picked yet ("render me 10 variants", "show me options") | **1: 2D variants** | `variants.html`, N numbered cards | `templates/variants_2d.html` |
| A variant is chosen, now shapes/sub-options differ ("which back?", "show differences") | **2: 3D compare** | `web/concepts.html` + STLs, served over http | `templates/compare_3d.html` + `templates/concepts_example.scad` |

Reference originals (a previous handheld project, from the project folder): `handheld/variants.html` (stage 1) and `handheld/web/concepts.html` served locally, for example at `http://localhost:8767/concepts.html` (stage 2). Copy the template, then replace the data block. Don't rebuild the page from scratch.

## Stage 1: N numbered 2D variants (default N = 10, or the number the user says)

1. **Fix the shared spec first.** Every variant carries the SAME hardware, and only shell, layout, colour and hand feel change. Put the spec recap block at the top (`.spec` grid) so the user sees what is constant.
2. **One JS data object per variant** (`V=[{n,name,tag,W,H,D,r|path,col,hold,front:[…],top:[…],left:[…],right:[…],notes:{Hold,Feel,Plus,Minus}}]`), units = mm, SVG `viewBox` in mm so everything is to scale. Front primitives in the template: screen (with a mock GUI + spectrum), stick, LED pad, knob, buttons, round buttons, battery LEDs/bar, screws, grille, slots, fan, thumbwheel, top knob, antenna, light bar, text. Edge ports: RJ45, USB-A, USB-C, HDMI, SMA, GPIO, µSD, 3.5, vent, knob, PTT, wheel, LEDs, pogo. Add new primitives in the same style when needed.
3. **Make the N variants really different**: layout (portrait/landscape/grip/split), silhouette (rounded, chamfered, pebble, spine/ridge, modular pack), material look (rugged frame + exposed screws, minimal hidden screws, light body). Use a different accent colour each. Each gets an honest Minus.
4. Keep these controls: **thumb reach** overlay (off by default), **size reference** (credit card / a known device / a competitor) and the click-to-mark sticky bar ("Your pick: #N").
5. Check it in the browser pane (`preview_start {url:"file:///…"}`) and screenshot every card. Fix overlapping ports, labels outside the viewBox and protrusions colliding with the edge views (raise `gapTop`).
6. **Ask for the number with AskUserQuestion**: 4 options = your recommended pick first "(Recommended)" plus 3 strong alternatives, and the user types any other number in Other. Keeping the pick inside the turn means a running `/work-until-limit` doesn't end.

## Stage 2: compare options A-D of the chosen variant in 3D

1. **Model the options in OpenSCAD** in one file with `SEL = "A".."D"` (see `templates/concepts_example.scad`). The front stays the chosen layout and only the body changes (e.g. flat slab / grip lobes / wedge taper / metal frame band).
2. **Colour groups for export.** In the shared lib, wrap every coloured piece in `cg("group", colour)`:
   ```
   GRP = "";
   module cg(name, c) { if (GRP == "") color(c) children(); else if (GRP == name) children(); }
   ```
   Then export per option and group: `openscad --backend=manifold -D 'SEL="B"' -D 'GRP="body"' --export-format=binstl -o web/stl/B_body.stl`. Shared parts are exported once from option A (`common_<group>.stl`). Run the exports in parallel (`&` … `wait`).
3. **Viewer = `templates/compare_3d.html`**. Edit `OPTS` (name, what, like, hand, plus, minus, `prof` = 2D side-profile path) and `PERS` (which group STLs exist per option, so missing groups don't 404). Keep: ALL 4 / A-D focus, front/back/**side (thickness)**/top views, the side view that lines the options up along Y and looks from +X so every profile shows, labels as sprites, phone-for-scale box, and cards with a profile sketch labelled front/back/top/bottom.
4. **Serve over http** (file:// can't fetch the STLs): add a `.claude/launch.json` config `python -m http.server <port> --bind 127.0.0.1 --directory <web dir>` and `preview_start {name}`. Check it: console errors, every option visible, side view shows the differences.
5. Write the cards in **plain language**: what it is, what it feels like (an everyday object), how it sits in the hand, one good, one bad. No bare codes like "SLAB/GRIP" without a sentence.
6. **Ask for the letter with AskUserQuestion**, recommendation first. If the answer mixes options ("A with clip-on grips"), take it literally: base on one option and turn the other into an add-on.

## Pitfalls (all hit for real)

- OpenSCAD preview colours difference-cut faces with the default yellow/orange. Wrap the negatives in `color(<body colour>)`.
- `--render` drops colours, so render previews for stills, and use the colour-group STLs for the web viewer.
- Empty colour groups write no STL, so list existing groups per option (`PERS`) to avoid 404 noise.
- A protrusion above the top edge (antenna, top knob) collides with the top edge view: give that variant a bigger `gapTop`.
- The user couldn't judge a static A-D render sheet ("I don't know what they mean"). Always ship stage 2 as the rotatable page, with the static sheet at most as an extra.
