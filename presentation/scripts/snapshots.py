"""Photographs the deck and embeds the pictures. Run after EVERY change to a slide, because transitions fly these pictures.

  python -I tools/snapshots.py          all slides
  python -I tools/snapshots.py 3 5      only these (model stills of other slides stay)

build/still<N>.webp   the 3D model alone (print, presenter view, no WebGL)
build/slide<N>.webp   text layer, 1920 x 1080, transparent (models, reliefs and data-live texts are stamped in live at take-off)
build/thumb<N>.webp   finished slide, 480 x 270, for the slide strip
"""
import io, sys

from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import build  # noqa: E402
from _browser import ROOT, launch, open_slide, page  # noqa: E402

CSS = """
.ui,.toast,.progress,.folio{visibility:hidden!important}
.shot-model .slide.active>:not(.three){visibility:hidden!important}
.shot-text .three,.shot-text .relief,.shot-text [data-live]{visibility:hidden!important}
.shot-text,html:has(.shot-text),.shot-text .viewport,.shot-text .stage,.shot-text .slide{background:transparent!important}
"""


def main(only):
    out = ROOT / "build"
    out.mkdir(exist_ok=True)
    build.main(quiet=True)
    shot = lambda pg, **k: Image.open(io.BytesIO(pg.screenshot(**k)))
    with sync_playwright() as p:
        b = launch(p)
        pg = page(b)
        open_slide(pg, 1, "?still")
        pg.add_style_tag(content=CSS)
        count = pg.evaluate("deck.count")
        for f in out.glob("*.webp"):                  # slides were added, removed or lost their model
            if int("".join(c for c in f.stem if c.isdigit()) or 0) > count:
                f.unlink()
        mode = lambda m: (pg.evaluate("m => { document.body.classList.remove('shot-model', 'shot-text'); if (m) document.body.classList.add(m); }", m), pg.wait_for_timeout(120))
        for n in only or range(1, count + 1):
            pg.evaluate("n => deck.go(n - 1)", n)
            pg.evaluate("deck.settled()")
            mode("")
            shot(pg).convert("RGB").resize((480, 270), Image.LANCZOS).save(out / f"thumb{n}.webp", "WEBP", quality=84, method=6)
            still = out / f"still{n}.webp"
            if pg.evaluate("!!document.querySelector('.slide.active .three[data-scene]')"):
                if not pg.evaluate("!!document.querySelector('.slide.active .three.three-active')"):
                    sys.exit(f"slide {n}: the 3D scene did not start (WebGL off, or an error in scenes.js; tools/check.py shows console errors)")
                mode("shot-model")
                box = pg.locator(".slide.active .three").first.bounding_box()
                shot(pg, clip=box).convert("RGB").save(still, "WEBP", quality=82, method=6)
            elif still.exists():
                still.unlink()
            mode("shot-text")
            shot(pg, omit_background=True).convert("RGBA").save(out / f"slide{n}.webp", "WEBP", quality=90, method=6)
            print(f"slide {n}/{count}", flush=True)
        b.close()
    build.main()


if __name__ == "__main__":
    main([int(x) for x in sys.argv[1:]])
