"""Shared by the tools: opens the built deck in headless Chrome with the graphics card on."""
import json, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
DECK = json.loads((ROOT / "deck.json").read_text(encoding="utf-8"))
FILE = ROOT / DECK.get("file", "presentation.html")
URL = FILE.as_uri()


def launch(p, args=()):
    a = ["--enable-gpu", "--ignore-gpu-blocklist", "--allow-file-access-from-files", *args]
    if sys.platform == "win32":
        a.append("--use-angle=d3d11")
    for channel in ("chrome", "msedge", None):
        try:
            return p.chromium.launch(channel=channel, headless=True, args=a)
        except Exception as e:
            err = e
    sys.exit(f"No Chrome, Edge or Playwright Chromium found: {err}")


def page(b, w=1920, h=1080, errors=None, requests=None):
    pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
    pg.set_default_timeout(180000)                    # several tools or agents at once can make the machine slow
    if errors is not None:
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: m.type in ("error", "warning") and "GPU stall" not in m.text and errors.append(m.text[:300]))
    if requests is not None:
        pg.on("request", lambda r: r.url.startswith(("http:", "https:")) and requests.append(r.url))
    return pg


def open_slide(pg, n, query=""):
    """Loads the deck freshly on slide n and waits until it can be used."""
    pg.goto("about:blank")
    pg.goto(URL + query + f"#{n}")
    pg.wait_for_function("window.deck && deck.index >= 0 && !deck.busy")
    pg.evaluate("deck.settled()")
