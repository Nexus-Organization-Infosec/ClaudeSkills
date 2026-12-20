"""Checks the built deck. Run after snapshots.py.

  python -I tools/check.py            everything (2 to 4 minutes)
  python -I tools/check.py --quick    content and layout only

Prints problems and writes check/slides.png (all slides in their final state). Look at that picture, the script cannot judge design.
"""
import io, json, pathlib, re, sys

from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from _browser import DECK, FILE, ROOT, launch, open_slide, page  # noqa: E402

LAYOUT = r"""() => {
  const s = document.querySelector('.slide.active'), out = [], leaves = [], S = document.getElementById('stage').getBoundingClientRect(), k = 1920 / S.width, pen = document.createElement('canvas').getContext('2d');
  const vis = e => { for (; e && e !== s; e = e.parentElement) { const c = getComputedStyle(e); if (c.visibility === 'hidden' || c.display === 'none' || +c.opacity < 0.05) return false; } return true; };
  const w = document.createTreeWalker(s, NodeFilter.SHOW_TEXT); let n, words = 0;
  while ((n = w.nextNode())) {
    const e = n.parentElement, t = n.textContent.trim();
    if (!t || e.closest('.notes, .card-points, .folio, script, style') || !vis(e)) continue;
    const r = document.createRange(), svg = e.closest('svg'); r.selectNodeContents(n);
    const size = parseFloat(getComputedStyle(e).fontSize) * (svg ? (svg.getScreenCTM() || { a: 1 }).a * k : 1);
    words += t.split(/\s+/).length;
    /* visible letters instead of the line box: matters for very large type */
    const cs = getComputedStyle(e), m = (pen.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`, pen.measureText(t)), z = size / parseFloat(cs.fontSize);
    const up = (m.fontBoundingBoxAscent - m.actualBoundingBoxAscent) * z, down = (m.fontBoundingBoxDescent - m.actualBoundingBoxDescent) * z;
    for (const b of r.getClientRects()) {
      if (b.width < 2) continue;
      const q = { x0: (b.left - S.left) * k, y0: (b.top - S.top) * k + up, x1: (b.right - S.left) * k, y1: (b.bottom - S.top) * k - down, t: t.slice(0, 40), e };
      leaves.push(q);
      if (q.x0 < -1 || q.y0 < -1 || q.x1 > 1921 || q.y1 > 1081) out.push(`text leaves the slide: "${q.t}"`);
      else if (q.x0 < 36 || q.x1 > 1884 || q.y1 > 1060) out.push(`text very close to the edge: "${q.t}"`);
    }
    if (size < 23.5 && !e.closest('.sources, .three')) out.push(`text too small (${Math.round(size)} px, at least 24): "${t.slice(0, 40)}"`);
  }
  for (let i = 0; i < leaves.length; i++) for (let j = i + 1; j < leaves.length; j++) {
    const a = leaves[i], b = leaves[j];
    if (a.e === b.e || a.e.contains(b.e) || b.e.contains(a.e)) continue;
    const x = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0), y = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
    if (x > 4 && y > 0.35 * Math.min(a.y1 - a.y0, b.y1 - b.y0)) out.push(`texts overlap: "${a.t}" and "${b.t}"`);
  }
  s.querySelectorAll('img').forEach(i => { if (!i.closest('.relief, .three') && i.naturalWidth === 0) out.push('picture missing: ' + (i.dataset.src || i.src.slice(0, 60))); });
  if (words > 60 && !s.querySelector('.sources')) out.push(`${words} words on the slide, aim for under 40`);
  if (!s.querySelector('.notes') && !s.querySelector('.sources')) out.push('no speaker notes');
  return { label: s.dataset.label, time: s.dataset.time || '', out: [...new Set(out)], model: !!s.querySelector('.three[data-scene]') };
}"""
FRAMES = """() => { window.__f = []; let l = performance.now(), a = l;
  const f = t => { if (t - l > 50) __f.push([Math.round(t - a), Math.round(t - l)]); l = t; if (t - a < 2600) requestAnimationFrame(f); }; requestAnimationFrame(f); }"""
problems = []


def bad(x):
    problems.append(x)
    print("PROBLEM", x, flush=True)


def secs(t):
    return sum(int(x) * 60 ** i for i, x in enumerate(reversed(t.split(":")))) if re.fullmatch(r"\d+(:\d\d)?", t or "") else 0


def ink(im):
    """Share of pixels that differ from the background: tells whether a model is there."""
    bg, small = im.getpixel((2, 2)), im.resize((160, 90))
    return sum(1 for y in range(90) for x in range(160) if sum(abs(a - b) for a, b in zip(small.getpixel((x, y)), bg)) > 40) / 14400


def grab(pg, q=None):
    im = Image.open(io.BytesIO(pg.screenshot())).convert("RGB")
    return im if q is None else im.resize((1920, 1080)).crop((max(0, q["x"]), max(0, q["y"]), min(1920, q["x"] + q["width"]), min(1080, q["y"] + q["height"])))


def content():
    text = (ROOT / "slides.html").read_text(encoding="utf-8")
    scenes = (ROOT / "scenes.js").read_text(encoding="utf-8")
    plain = re.sub(r"<[^>]+>", " ", re.sub(r"<!--.*?-->", "", text, flags=re.S))
    for w in DECK.get("forbidden", []):
        if re.search(re.escape(w), text + scenes, re.I):
            bad(f"forbidden word in the slides or scenes: {w}")
    for name, rx in (("IP address", r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), ("e-mail address", r"[\w.+-]+@[\w-]+\.[a-z]{2,}"), ("MAC address", r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b")):
        if name == "IP address" and DECK.get("allowIPs"):     # a talk about networks
            continue
        for m in sorted(set(re.findall(rx, plain, re.I))):
            bad(f"{name} in the text, intended? {m}")
    if re.search(r"""src=["']https?:|<link|url\(["']?https?:|@import""", text + (ROOT / "slides.css").read_text(encoding="utf-8")):
        bad("resource loaded from the internet: the deck must work offline")
    notes = json.loads((ROOT / "sources.json").read_text(encoding="utf-8")) if (ROOT / "sources.json").exists() else {}
    if "data-scene=" in text:
        for m in sorted(set(re.findall(r"\.load\(\s*['\"]([^'\"]+)", scenes))):
            if m not in notes:
                bad(f"model '{m}' has no entry in sources.json")
                continue
            if re.search(r"BY", notes[m].get("licence", "")) and not notes[m].get("changes"):
                bad(f"sources.json: '{m}' is CC BY, so \"changes\" must say what was changed (or \"none\"), here and on the sources slide")
            if notes[m]["author"] not in plain or notes[m]["url"].split("/")[-1] not in plain:
                bad(f"the sources slide does not credit '{m}': \"{notes[m]['title']}\" by {notes[m]['author']}, {notes[m]['licence']}, {notes[m]['url']}")
    if 'class="checklist' in text and "Manzyk" not in plain:
        bad("the sources slide does not credit the checklist: \"Stroke Checkbox\" by Andrew Manzyk, uiverse.io, MIT, adapted")
    for f in sorted((ROOT / "assets" / "images").glob("*")):
        if f'"{f.stem}"' in text and f.stem not in notes:
            bad(f"picture '{f.stem}' has no entry in sources.json (own picture: \"author\": \"own\")")


def main(quick):
    out = ROOT / "check"
    out.mkdir(exist_ok=True)
    errors, net, shots, models, inks, total = [], [], [], [], {}, 0
    content()
    with sync_playwright() as p:
        b = launch(p)
        pg = page(b, errors=errors, requests=net)
        open_slide(pg, 1, "?still")
        n = pg.evaluate("deck.count")
        for i in range(1, n + 1):                    # final state of every slide: layout, text, model visible
            pg.evaluate("i => deck.go(i - 1)", i)
            pg.evaluate("deck.settled()")
            r = pg.evaluate(LAYOUT)
            total += secs(r["time"])
            for x in r["out"]:
                bad(f"slide {i} ({r['label']}): {x}")
            shots.append(grab(pg).resize((640, 360), Image.LANCZOS))
            if r["model"]:
                q = pg.locator(".slide.active .three").first.bounding_box()
                models.append(i)
                inks[i] = (ink(grab(pg, q)), q)
                if inks[i][0] < 0.04:
                    bad(f"slide {i}: the 3D model is hardly visible in its final state")
        pg.close()
        sheet = Image.new("RGB", (3 * 648, -(-n // 3) * 368), (120, 120, 120))
        for i, im in enumerate(shots):
            sheet.paste(im, ((i % 3) * 648, (i // 3) * 368))
        sheet.save(out / "slides.png")
        goal, top = round(DECK.get("goalMinutes", 7) * 60), round(DECK.get("maxMinutes", 10) * 60)
        print(f"{n} slides, planned talk {total // 60}:{total % 60:02d} (goal {goal // 60}:{goal % 60:02d}, limit {top // 60}:{top % 60:02d})")
        if total > goal * 1.1:
            bad("planned time is over the goal: shorten notes or slides")
        have = len(list((ROOT / "build").glob("slide*.webp")))
        if have != n:
            bad(f"{have} slide pictures for {n} slides: run tools/snapshots.py")
        if FILE.stat().st_mtime < max((ROOT / f).stat().st_mtime for f in ("slides.html", "slides.css", "scenes.js", "deck.json")):
            bad("sources are newer than the built file: run tools/snapshots.py")
        if not quick:
            behaviour(b, n, models, inks, errors, net)
        b.close()
    for x in sorted(set(errors)):
        bad("console: " + x)
    for x in sorted(set(net)):
        bad("network request, the deck must work offline: " + x)
    print(f"\n{len(problems) or 'no'} problems. Now look at {out / 'slides.png'}")


def behaviour(b, n, models, inks, errors, net):
    pg = page(b, 1280, 720, errors, net)
    open_slide(pg, 1)
    for i in range(2, n + 1):                        # the normal way through the talk
        pg.evaluate(FRAMES)
        pg.keyboard.press("ArrowRight")
        pg.wait_for_timeout(5200 if i in models else 2800)
        for at, d in pg.evaluate("__f"):
            (bad if d > 90 else print)(f"slide {i}: frame of {d} ms, {at} ms after the key press")
    if pg.evaluate("deck.quality") < 1:
        print("note: the engine lowered the 3D resolution, this machine is at its limit")

    def there(i, how):
        pg.evaluate("deck.settled()")
        pg.wait_for_timeout(4200)
        if pg.evaluate("deck.index") != i - 1:
            bad(f"slide {i}, {how}: landed on slide {pg.evaluate('deck.index') + 1}")
            return
        full, q = inks[i]
        now = ink(grab(pg, q))
        if now < 0.45 * full:
            bad(f"slide {i}, {how}: model missing or incomplete ({now:.0%} of its frame filled instead of {full:.0%}). Ignore this if the scene moves it away on purpose.")
    for i in models:                                 # come back to a model that was left half built
        open_slide(pg, i)
        pg.wait_for_timeout(500)
        a, z = ("ArrowRight", "ArrowLeft") if i < n else ("ArrowLeft", "ArrowRight")
        pg.keyboard.press(a)
        pg.wait_for_timeout(250)
        pg.keyboard.press(z)
        there(i, "left early and back")
        for key in (a, z, a, z):
            pg.keyboard.press(key)
            pg.wait_for_timeout(120)
        there(i, "quickly back and forth")
    open_slide(pg, 1)
    for _ in range(4):
        pg.keyboard.press("ArrowRight")
        pg.wait_for_timeout(60)
    pg.wait_for_timeout(2500)
    if pg.evaluate("deck.index") != min(4, n - 1):
        bad(f"4 quick presses landed on slide {pg.evaluate('deck.index') + 1}")
    open_slide(pg, 1)
    pg.mouse.move(400, 300)
    for d, want in ((1, 1), (-1, 0)):                # touchpad swipe with inertia moves exactly one slide
        for v in (12, 40, 70, 60, 45, 34, 26, 20, 15, 11, 8, 6, 4, 2, 1):
            pg.mouse.wheel(d * v, 1)
            pg.wait_for_timeout(16)
        pg.wait_for_timeout(2000)
        if pg.evaluate("deck.index") != want:
            bad(f"swipe landed on slide {pg.evaluate('deck.index') + 1} instead of {want + 1} (repeat with nothing else running: a busy machine tears the gesture apart)")
    with pg.context.expect_page() as pop:            # the presenter view moves the slides
        pg.keyboard.press("p")
    v = pop.value
    v.on("pageerror", lambda e: errors.append("presenter: " + str(e)))
    v.wait_for_timeout(1200)
    v.keyboard.press("ArrowRight")
    v.wait_for_timeout(1800)
    if pg.evaluate("deck.index") != 1:
        bad("presenter view does not move the slides")
    v.close()
    for q, want in (("?still", n), ("?print=cards", -(-n // 4))):
        pg.goto("about:blank")
        pg.goto(FILE.as_uri() + q)
        pg.wait_for_timeout(1500)
        pages = len(re.findall(rb"/Type\s*/Page\b", pg.pdf(prefer_css_page_size=True, print_background=True)))
        if pages != want:
            bad(f"print {q}: {pages} pages instead of {want}")


if __name__ == "__main__":
    main("--quick" in sys.argv)
