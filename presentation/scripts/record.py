"""Records slide changes in real time and lays the frames out with timestamps, to find jumps, freezes and collisions.

  python -I tools/record.py                     every change forwards
  python -I tools/record.py --mode back         backwards
  python -I tools/record.py --mode fast         second key press after 450 ms
  python -I tools/record.py --mode early        leaves every slide 2 s after entering it, while parts are still missing
  python -I tools/record.py --slides 3,5        only arriving on these slides
  python -I tools/record.py --scene 5           what the 3D scene of slide 5 does: 12 large frames -> check/scene_05.jpg
  python -I tools/record.py --scene 5 --at 2400,2600,2800   frames at exactly these ms after entering

check/transitions/<mode>_<slide>.jpg   24 frames from -40 ms to 3.6 s after the key press
check/transitions/<mode>_<slide>.json  first visible motion, single-frame jumps, freezes, long frames
Run it alone: other load on the machine shows up as stutter.
"""
import argparse, base64, io, json, pathlib, sys

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from _browser import ROOT, launch, open_slide, page  # noqa: E402

AT = [-40, 20, 60, 110, 170, 240, 320, 420, 530, 650, 780, 920, 1070, 1230, 1400, 1580, 1780, 2000, 2250, 2500, 2800, 3100, 3350, 3600]
WATCH = """() => { window.__g = []; window.__k = null; addEventListener('keydown', () => { window.__k = window.__k || performance.now(); }, { capture: true });
  window.__off = Date.now() / 1000 - performance.now() / 1000; let l = performance.now();
  const f = t => { if (t - l > 34) __g.push([t, t - l]); l = t; requestAnimationFrame(f); }; requestAnimationFrame(f); }"""


def measure(fr):
    """fr: [(ms, picture)]. Compares neighbouring frames, small and grey."""
    small = [(t, im.convert("L").resize((160, 90))) for t, im in fr if -100 <= t <= 3600]
    d = [(b[0], b[0] - a[0], ImageStat.Stat(ImageChops.difference(a[1], b[1])).mean[0]) for a, b in zip(small, small[1:])]
    jumps, freezes, start = [], [], None
    for i, (t, gap, v) in enumerate(d):
        if 240 < gap < 280:                          # Chrome's recorder drops about 255 ms once when a page calms down: not a fault of the deck
            start = None
            continue
        near = sorted(x[2] for x in d[max(0, i - 4):i + 5])
        if v > 2.2 and v > 3 * max(0.35, near[len(near) // 2]):
            jumps.append({"ms": t, "strength": round(v, 1)})
        if v < 0.06:
            start = t - gap if start is None else start
        else:
            if start is not None and t - gap - start > 140 and 0 <= start < 1000:   # later on, calm is wanted
                freezes.append([start, t - gap])
            start = None
    return {"first_motion_ms": next((t for t, g, v in d if t > 0 and v > 0.25), None), "jumps": jumps, "freezes_ms": freezes}


def lettering():
    try:
        return ImageFont.truetype("consolab.ttf", 20)
    except OSError:
        return ImageFont.load_default()


def film(pg, cdp, frames, key, ms, again=False, size=(1280, 720)):
    """Presses a key and records for ms. Returns the pictures with their time after the key press, and the long frames."""
    frames.clear()
    pg.evaluate(WATCH)
    cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 80, "maxWidth": size[0], "maxHeight": size[1], "everyNthFrame": 1})
    pg.wait_for_timeout(250)
    pg.keyboard.press(key)
    if again:
        pg.wait_for_timeout(450)
        pg.keyboard.press(key)
    pg.wait_for_timeout(ms)
    cdp.send("Page.stopScreencast")
    t, off = pg.evaluate("[__k, __off]")
    raw = sorted(((round((a - t / 1000 - off) * 1000), d) for a, d in list(frames)), key=lambda q: q[0])
    return raw, [[round(a - t), round(c)] for a, c in pg.evaluate("__g") if -50 < a - t < 2600 and c > 45]


def picture(d):
    return Image.open(io.BytesIO(base64.b64decode(d))).convert("RGB")


def lay_out(raw, at, cols, w, font):
    h = w * 9 // 16
    sheet = Image.new("RGB", (cols * (w + 8), -(-len(at) // cols) * (h + 8)), (110, 110, 110))
    for i, t in enumerate(at):                       # what was on screen at that moment
        im = picture(([q for q in raw if q[0] <= t] or raw[:1])[-1][1]).resize((w, h), Image.LANCZOS)
        g = ImageDraw.Draw(im)
        g.rectangle((0, h - 26, 96, h), fill=(0, 0, 0))
        g.text((6, h - 24), f"{t} ms", font=font, fill=(255, 225, 90))
        sheet.paste(im, ((i % cols) * (w + 8), (i // cols) * (h + 8)))
    return sheet


def recorder(b, errors):
    frames = []
    pg = page(b, 1280, 720, errors)
    cdp = pg.context.new_cdp_session(pg)

    def on(e):
        frames.append((e["metadata"]["timestamp"], e["data"]))
        cdp.send("Page.screencastFrameAck", {"sessionId": e["sessionId"]})
    cdp.on("Page.screencastFrame", on)
    return pg, cdp, frames


def scene(n, at):
    errors = []
    with sync_playwright() as p:
        b = launch(p)
        pg, cdp, frames = recorder(b, errors)
        open_slide(pg, max(1, n - 1) if n > 1 else 2)
        pg.wait_for_timeout(5000)
        busy = pg.evaluate("n => { const e = deck.slide(n - 1).querySelector('[data-scene]'); return e ? (SCENES[e.dataset.scene] || {}).busy || 3500 : 3500; }", n)
        at = at or [round(200 + i * (busy + 600) / 11) for i in range(12)]
        raw, _ = film(pg, cdp, frames, "ArrowRight" if n > 1 else "ArrowLeft", max(at) + 400)
        b.close()
    f = ROOT / "check" / f"scene_{n:02d}.jpg"
    f.parent.mkdir(exist_ok=True)
    lay_out(raw, at, 3, 960, lettering()).save(f, quality=90)
    print(f"{f}  at {at} ms")
    for e in sorted(set(errors)):
        print("console:", e)


def main(mode, slides):
    out = ROOT / "check" / "transitions"
    out.mkdir(parents=True, exist_ok=True)
    font, errors = lettering(), []
    with sync_playwright() as p:
        b = launch(p)
        pg, cdp, frames = recorder(b, errors)
        open_slide(pg, 1)
        n = pg.evaluate("deck.count")
        fits = {"forward": lambda x: 1 < x <= n, "back": lambda x: 1 <= x < n, "fast": lambda x: 1 < x < n, "early": lambda x: 1 < x < n}[mode]
        for x in [x for x in (slides or range(1, n + 1)) if fits(x)]:
            open_slide(pg, x + 1 if mode == "back" else x - 1)
            pg.wait_for_timeout(5500)
            if mode == "early":
                pg.keyboard.press("ArrowRight")
                pg.wait_for_timeout(1750)
            raw, slow = film(pg, cdp, frames, "ArrowLeft" if mode == "back" else "ArrowRight", 3900, mode == "fast")
            if not raw:
                print(f"slide {x}: nothing recorded")
                continue
            name = f"{mode}_{x:02d}"
            lay_out(raw, AT, 4, 480, font).save(out / f"{name}.jpg", quality=88)
            m = measure([(t, picture(d)) for t, d in raw if t <= 3600])
            m["long_frames_ms"] = slow
            (out / f"{name}.json").write_text(json.dumps(m, indent=1), encoding="utf-8")
            flag = "  <-- look at the sheet" if m["jumps"] or m["freezes_ms"] or (m["first_motion_ms"] or 999) > 130 else ""
            print(f"{name}: first motion {m['first_motion_ms']} ms, jumps {[j['ms'] for j in m['jumps']]}, freezes {m['freezes_ms']}, long frames {m['long_frames_ms']}{flag}", flush=True)
        b.close()
    for e in sorted(set(errors)):
        print("console:", e)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("forward", "back", "fast", "early"), default="forward")
    ap.add_argument("--slides", default="")
    ap.add_argument("--scene", type=int)
    ap.add_argument("--at", default="")
    o = ap.parse_args()
    if o.scene:
        scene(o.scene, [int(x) for x in o.at.split(",") if x])
    else:
        main(o.mode, [int(x) for x in o.slides.split(",") if x])
