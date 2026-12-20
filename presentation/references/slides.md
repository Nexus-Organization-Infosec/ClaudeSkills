# Slides: markup, components, effects

Contents: skeleton · entrance and timing · text effects · components · pictures and reliefs · transitions · theme, fonts, language · keys

The stage is always 1920 x 1080 and scaled as a whole. Position with `left/top/width` in stage pixels, either inline or in `slides.css`. Safe area: 120 px left and right, 90 px top, 60 px bottom.

## Skeleton

```html
<section class="slide" data-label="Ticket support" data-time="0:50" data-transition="columns">
  <div class="head">
    <h2 data-anim style="--d:0">Ticket support</h2>
    <p class="lead" data-anim style="--d:1">Help by phone and mail</p>
  </div>
  ... components ...
  <aside class="notes">
    <p>Spoken text in full sentences, <b>key words bold</b>.</p>
    <p class="reserve"><b>For questions:</b> facts that are not part of the planned talk.</p>
  </aside>
  <ul class="card-points"><li>Key words for the index card</li></ul>
</section>
```

`data-label` is shown in strip, cards and presenter view. `data-time` is the planned time; leave it empty on the sources slide. The DOM always holds the final state, effects only play towards it. That keeps print, presenter view and reduced motion correct, so never hide content that only a script would reveal.

## Entrance and timing

| Attribute | Effect |
|---|---|
| `data-anim style="--d:3"` | rises and fades in, staggered by `--d` (62 ms each). The default for text. |
| `data-late` | plain fade, for SVG drawings, rules and tables. Without it they pop in before the text. |
| `data-at="2500"` | appears 2.5 s after entering the slide; combine with the action of a model |
| `data-check-at="1800"` on a checkbox | ticks itself |

All of them wait for `--late`, which the engine sets while the old slide is still in the way. Own CSS animations should do the same: `animation-delay:calc(.8s + var(--late,0ms))`, and need `.slide.active` in front of the selector so that they replay on every visit.

Keep the last text below `--d:8`. Text that arrives later than about 1.2 s feels like a delay.

## Text effects

| Markup | Effect |
|---|---|
| `class="pxtext" data-fx="pixeltext" data-intro="1400"` | headline builds up from pixels, then turns sharp. Title and closing slide only. |
| `data-fx="decode" data-delay="700"` | resolves out of 0 and 1 |
| `data-fx="type" data-speed="30"` | types itself |
| `data-count="42" data-pad="4" data-delay="900" data-dur="900"` | counts up |
| `data-seq="New\|Checked\|Ready" data-seq-at="0\|3000\|5000"` | value changes over time |

Add **`data-live`** to every text that changes while the slide runs (`data-count`, `data-seq`, values set by a scene). Otherwise the picture used for leaving the slide shows the final value and the text jumps when someone moves on early. `data-live` text must sit on one line in one colour. Parts with `data-at` and open checkboxes need nothing, the engine leaves them out of the picture until they have appeared.

## Components

All in `engine/base.css`, shown in the starter deck. `class="abs"` makes an element absolutely positioned.

| Class | For |
|---|---|
| `.title-block`, `.title-logo`, `.title-sub`, `.title-name` | title and closing slide |
| `.points` | at most four short points |
| `.facts` | two to four strong statements between hairlines |
| `.tags` (`dl`) | small caption over a big value, side by side |
| `.spec` (`dl > div > dt + dd`) | one concrete record, e.g. a device, a set-up |
| `.stages` (`span data-at` + `i`) | stations that light up one after the other |
| `.rows` (`li data-at > h3 + p`) | headed lines, dimmed until their moment |
| `.icon-grid` with `.pixel-icon` | overview; `button data-go="5"` jumps to slide 5 |
| `.route` (SVG) | a process as a transit line that fills up |
| `.pairs` | situation, arrow, result |
| `.checklist` | ticks itself, can also be clicked |
| `.takeaway` | the one sentence at the bottom left |
| `.sources` (`dl`) | credits |

Checklist item (the checkbox is third-party, so the sources slide needs: “Stroke Checkbox” by Andrew Manzyk, uiverse.io, MIT, adapted):

```html
<li><label><input type="checkbox" checked data-check-at="1800"><span class="mark"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="1" y="1" width="22" height="22" rx="3"/><polyline points="5 12 10 17 19 7" stroke-width="3"/></svg>Check the cables</span></label></li>
```

Pixel icons: `laptop, headset, server, pin, doc` exist; add own ones as 12 strings of 12 characters in `window.ICONS` (see `scenes.js`).

Need something else, such as a floor plan, a layer model or a timeline? Draw it as SVG in the same language: 2 to 3 px hairlines in `--line2`, one accent, `--display` type from 26 px up.

## Pictures and reliefs

- `<img data-src="logo" alt="...">` embeds `assets/images/logo.*`. A picture named `logo` is also shown while loading.
- `<div class="relief full" data-relief="rack" data-alt="Server rack" data-intro="2400" data-origin="0.74,0.5"></div>` shows the picture as a pixel relief that builds up, tilts towards the mouse and sends a wave on click. Put `<div class="scrim scrim-left"></div>` above it when text lies over the photo.
- `data-sharp` on a relief: after the build-up the pixels lie down and a front (`data-spark="#FFD23F"`) turns them into the real, sharp picture. A click makes it pixels again for one wave. Use it for pictures with small text or numbers, with `data-bright="1"` and a picture in the exact aspect ratio of its box.
- A logo with transparency: `data-fit="contain"`, plus size and position. Works well as a morph target.
- Options per picture in `deck.json`: `"images": {"rack": {"crop": [0.1, 0, 0.9, 1], "mirror": true, "duotone": ["#0B100D", "#62806A", "#EEF3EF"]}}`. Duotone turns photos from different sources into one family.
- Pictures need a bright subject on a dark ground; a relief of a busy, evenly lit photo is just noise.

## Transitions

`data-transition` on a slide decides how the slide **before** it leaves. Going back plays it mirrored.

| Name | Look | Fits |
|---|---|---|
| `wind` | blown away sideways | after the title |
| `crumble` | falls apart downwards | before an ending |
| `swirl` | drawn into the middle | before something round |
| `explode` | bursts from the middle, or from the last click | overview |
| `columns` / `rows` | strips slide away | technical topics |
| `stream` | flows into the new object | before a model |
| `zoom` | fly through | change of place |
| `scales` | peels off like scales | calm change |
| `suck` | drawn out through the bottom | before sources |
| `stars` | star flight | outlook, once per deck |
| `page` | page turns | documents, once per deck |

Without the attribute every slide still gets its own one. `data-morph="wind|stream|vortex"` is the strongest effect: going forward, the tiles of the old slide fly together and *become* the model or relief of the new one. Use it two or three times, where the change of topic deserves it. The slide then needs exactly one `.three` or `.relief`, and the old slide enough content to make it from.

## Theme, fonts, language

`deck.json` → `theme`: `bg`, `text`, `accent`; the others (`bg2, bg3, line, line2, muted, dim, text2, accentD, accentL, warn`) are derived and can be overridden. `build.py` warns about weak contrast. In CSS only use the variables, e.g. `var(--accent-l)`.

System fonts differ between computers. If the deck is shown on another machine, put a freely licensed font into `assets/fonts` and list it: `"fonts": [{"family": "Barlow Condensed", "file": "BarlowCondensed-Bold.woff2", "weight": 700}]`, then name it first in `display`. Credit it on the sources slide.

`lang` switches the interface (`en` and `de` are built in); other languages go into `strings`, with the keys from `engine/strings.js`.

## Keys

`→ ↓ Space` next · `← ↑` back · number + `Enter` jump · `F` fullscreen · `R` play the effects of this slide again · `P` presenter view · `N` notes · `K` print index cards · `B` black · `Ctrl+P` PDF · `?` help. Two fingers sideways on the touchpad change slides. Hovering over the slide number opens the strip with all slides.
