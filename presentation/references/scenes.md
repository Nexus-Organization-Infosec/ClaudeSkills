# 3D scenes

Contents: placing a scene · definition · the `a` API · build-up modes · recipes · pitfalls

three.js r149 is embedded automatically as soon as a slide has a `data-scene`.

## Placing a scene

```html
<div class="three" data-scene="phone" data-alt="Desk phone" style="left:1180px;top:260px;width:660px;height:640px"></div>
```

One scene per slide. The box only sets the camera frame: the canvas behind it covers the whole slide, so flying pixels and a vehicle leaving the picture are never clipped. Visitors can tilt the model with the mouse, and a click sends a pixel wave over it.

## Definition

```js
window.SCENES = {
  phone: {
    fov: 30,              // camera angle
    tiltX: .6, tiltY: .2, // how far the model follows the mouse
    shadow: 4,            // half size of the area with shadows, in scene units
    exposure: 1.05,
    busy: 9000,           // ms until the action is over; before that no background work
    at: 1800,             // clock position at which a data-morph hands over: model complete, action not yet started
    build(a) {
      a.camera.position.set(0, 2.2, 6.4);
      a.camera.lookAt(0, 0.8, 0);
      return a.load('phone', 3.2, { rotY: -0.5 }).then(model => {
        if (!model) return;
        a.root.add(model);
        a.assemble(model, { mode: 'gather', dur: 560, fly: 780, px: 2.4, count: 80000 });
        if (a.instant) return;             // still, print, reduced motion: leave the final state
        const b0 = a.now();
        a.anims.push(ms => { const t = ms - b0; /* move parts, depending only on t */ });
      });
    },
  },
};
```

`build` must return its promise; the loader waits for it. Make every animation a pure function of `t`. No counters that add up per frame, otherwise slow machines and revisits show something else.

## The `a` API

| | |
|---|---|
| `a.load(name, size, {rotY})` | loads `assets/models/<name>.glb`, scales its longest side to `size`, stands it on the ground, centred. Returns a group; `group.children[0]` is the model itself. |
| `a.assemble(obj, opts)` | pixel build-up, see below. Add the object to `a.root` first. |
| `a.anims.push(ms => ...)` | runs every frame with the scene clock |
| `a.now()`, `a.instant` | scene clock; true when only the final state counts |
| `a.wave(worldPoint, obj)` | sends a pixel wave, e.g. when something lands. Without `obj` it runs over every assembled object of the scene, with `obj` only over that one. |
| `a.onHit = hit => true` | own reaction to a click (raycaster hit). Return true to suppress the wave. |
| `a.label(html, vector3, at, cls, until, obj)` | HTML label that follows a point; `cls`: `left`, `right` |
| `a.enter(obj, at, 'drop' \| 'grow' \| 'scale', seconds)` | simple appearance of an extra part |
| `a.canvasTexture(w, h, (ctx, done) => {...; done();})` | labels, displays, stickers |
| `a.image('logo')` | promise of an embedded picture, for drawing on canvases |
| `a.smoothEdges(geometry, 35)` | new geometry with soft shading, only edges above 35° stay hard. Makes faceted low-poly models look much better. If a model stays faceted, its material has `flatShading` on. |
| `a.theme`, `a.colors` | theme colours as `'#hex'` and as numbers: `bg, bg3, line, line2, text, muted, accentD, accent, accentL` |
| `a.toStage(vector3)` | world point to slide pixels |
| `a.cloud()` | smoke over the whole window: `jet`, `push`, `fill`, `clear` |
| `a.T`, `a.scene`, `a.camera`, `a.root` | three.js and the raw objects |

Light is set up: room reflections, key light with soft shadow, rim light in the accent colour, invisible ground that only catches shadow (`ground: false` removes it).

## Build-up modes

`a.assemble(obj, { mode, axis, rel, from, dur, fly, px, count, delay })`

| `mode` | Look | Typical options |
|---|---|---|
| `wave` | front runs over the surface from a point | `rel: [0, .5, 1]` (point as share of the box), `dur: 1200` |
| `rain` | pixels fall from above | `axis: [0, 1, 0], dur: 800, fly: 700` |
| `vortex` | swirl around the model | `axis: [0, 1, 0], dur: 620, fly: 720` |
| `print` | layer by layer | `axis: [0, 1, 0], dur: 1900, fly: 480` (tall things: racks, buildings) |
| `stream` | arc from one direction | `from: [-3.4, .9, .6], axis: [1, .25, 0], dur: 850, fly: 780` |
| `gather` | from everywhere | `rel: [.5, .5, .5], dur: 560, fly: 780` |

`dur` is how long the front takes through the model, `fly` how long one pixel travels, so the model is complete after about `dur + 1.2 * fly`. Keep that under two seconds. `px` is the pixel size on screen: 2 to 2.6 looks fine, above 4 coarse. `count` limits the points, 80,000 to 120,000 is fine. The shadow grows with it on its own. Use a different mode on every slide.

Assemble parts that move later separately if they move during the build-up, otherwise together with the model.

## Recipes

**Recolour.** Found models rarely fit together. Go through the materials once: `model.traverse(o => { if (o.isMesh && look[o.material.name]) o.material = look[o.material.name]; })`. Two or three tones per model, metalness 0 to .3 for plastic, .6 to .9 for metal, roughness never below .2. Film-like tone mapping makes strong colours paler than their hex value: if amber turns yellow or brown turns brick red, darken the colour or lower `exposure` (down to about .55) and judge by the frames.

**A display that shows something.** Draw on a canvas, use it as `MeshBasicMaterial({ map, toneMapped: false })`. Redraw only when the content changes and at most 20 times per second, then set `needsUpdate`; canvas size up to about 800 x 500. Uploading large textures every frame is the most common cause of stutter. If the screen mesh has no UVs, compute them from the position of its corners.

**Moving one part.** Parts of downloaded models often live in rotated and scaled parent groups. Define the movement in scene space and convert it: `inv = new T.Matrix4().copy(part.parent.matrixWorld).invert().multiply(model.matrixWorld)`, then transform direction vectors with it. Rotate around the part's own centre, not around the origin. Check frames from start, middle and end in full size: parts like to pass through the body or fly out of frame.

**One mesh, several keys.** If all keys are one mesh, split the triangles into connected groups and move the vertices of one group.

**Something lands.** Let the part fall with `1 - k³`, then call `a.wave(part.getWorldPosition(new T.Vector3()))` in the frame it touches. That connects the action with the pixel look.

**Vehicle with smoke.** `const smoke = a.cloud();` then per frame `smoke.jet(a.toStage(p), a.toStage(q), { r: 14, vx: -420, vy: -30, d: 4, l: .5 })` at the exhaust. `smoke.fill(p, q, 2600)` lets it swell over the whole slide, `smoke.clear(2200)` blows it away (always end with it, smoke does not vanish by itself and would lie over the text), `smoke.push(p, { r: 160, vx })` lets the returning vehicle push it aside. Start with thin exhaust and let the big cloud grow out of it; a cloud that appears at once looks like a mistake. Take the time: exhaust 2 s, fill 2.5 s, clear 2 s.

**Writing.** For handwriting use single-stroke fonts (Hershey, public domain), reveal the strokes by length and let the pen tip follow the same curve. Keep the pen down during short gaps.

## Pitfalls

- Never share materials between scenes or visits. `a.load` clones them; do not cache your own materials outside `build`.
- `toneMapped: false` and `encoding = T.sRGBEncoding` for canvas textures, otherwise colours look washed out.
- `a.instant` must show a good final picture: it becomes the print version, the strip thumbnail and the fallback.
- If the model leaves the slide during its action, bring it back at the end. Otherwise the speaker talks in front of an empty slide.
- Text that a scene changes in the DOM needs `data-live` (see slides.md).
- Set `busy` honestly. The engine prepares other slides once a scene is calm; a value that is too small causes a hitch in the middle of the action.
