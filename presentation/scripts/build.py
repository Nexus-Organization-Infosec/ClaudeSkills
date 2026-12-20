"""Bundles a deck project into one offline HTML file.

  python -I tools/build.py            writes presentation.html (name: deck.json "file")

Reads deck.json, slides.html, slides.css, scenes.js, assets/images/*, assets/models/*.glb and build/*.webp (made by snapshots.py).
Only what the slides actually use is embedded. Needs Python with Pillow.
"""
import base64, html, io, json, pathlib, re, sys

from PIL import Image, ImageOps

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
KINDS = {"wind", "crumble", "swirl", "explode", "columns", "rows", "stream", "zoom", "scales", "suck", "stars", "page"}


def rgb(h):
    h = h.lstrip("#")
    h = "".join(c * 2 for c in h) if len(h) == 3 else h
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def hexa(c):
    return "#" + "".join("%02X" % max(0, min(255, round(v))) for v in c)


def mix(a, b, t):
    return hexa([x + (y - x) * t for x, y in zip(rgb(a), rgb(b))])


def lum(h):
    v = [c / 255 for c in rgb(h)]
    v = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in v]
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


def contrast(a, b):
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def theme(t):
    """bg, text and accent are enough, everything else is derived from them (and can be set explicitly)."""
    bg, text, acc = (hexa(rgb(t[k])) for k in ("bg", "text", "accent"))
    dark = lum(bg) < 0.2
    out = {"bg": bg, "text": text, "accent": acc,
           "bgDeep": mix(bg, "#000000", 0.28) if dark else mix(bg, text, 0.05), "bg2": mix(bg, text, 0.035), "bg3": mix(bg, text, 0.075),
           "line": mix(bg, text, 0.13), "line2": mix(bg, text, 0.22), "dim": mix(bg, text, 0.56), "muted": mix(bg, text, 0.70), "text2": mix(bg, text, 0.84),
           "accentD": mix(acc, bg, 0.35), "accentL": mix(acc, "#FFFFFF", 0.36) if dark else mix(acc, "#000000", 0.25), "warn": "#E2B14F" if dark else "#9A6200"}
    out.update({k: hexa(rgb(v)) for k, v in t.items() if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{3,6}", v)})
    for name, fg, need in (("text", out["text"], 7), ("muted", out["muted"], 4.5), ("accentL", out["accentL"], 4.5), ("accent", out["accent"], 3), ("dim", out["dim"], 3)):
        c = contrast(fg, bg)
        if c < need:
            warn(f"theme: {name} {fg} on {bg} has contrast {c:.1f}, should be at least {need}")
    return out, dark


WARN = []


def warn(x):
    WARN.append(x)
    print("WARNING", x)


def url(data, mime):
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def picture(path, o):
    im = ImageOps.exif_transpose(Image.open(path))
    alpha = im.mode in ("RGBA", "LA", "P") and "A" in im.convert("RGBA").getbands() and im.convert("RGBA").getchannel("A").getextrema()[0] < 255
    im = im.convert("RGBA" if alpha else "RGB")
    if o.get("crop"):                                # [left, top, right, bottom] as shares 0..1
        l, t, r, b = o["crop"]
        im = im.crop((round(l * im.width), round(t * im.height), round(r * im.width), round(b * im.height)))
    if o.get("mirror"):
        im = ImageOps.mirror(im)
    if alpha and o.get("trim", True):
        im = im.crop(im.getbbox())
        pad = max(4, im.width // 60)                 # keeps the outermost relief pixels inside the box
        im = ImageOps.expand(im, pad, (0, 0, 0, 0))
    if o.get("duotone") and not alpha:               # dark, mid, light colours: makes mixed photos look like one family
        g = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1)
        im = ImageOps.colorize(g, black=o["duotone"][0], mid=o["duotone"][1], white=o["duotone"][2])
    return im, alpha


def encode(im, width, alpha, quality):
    if im.width > width:
        im = im.resize((width, max(1, round(width * im.height / im.width))), Image.LANCZOS)
    buf = io.BytesIO()
    if alpha:
        im.save(buf, "PNG", optimize=True)
        return url(buf.getvalue(), "image/png")
    im.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
    return url(buf.getvalue(), "image/jpeg")


def main(quiet=False):
    WARN.clear()
    deck = json.loads((ROOT / "deck.json").read_text(encoding="utf-8"))
    slides = (ROOT / "slides.html").read_text(encoding="utf-8")
    scenes = (ROOT / "scenes.js").read_text(encoding="utf-8") if (ROOT / "scenes.js").exists() else ""
    body = re.sub(r"<!--.*?-->", "", slides, flags=re.S)
    th, dark = theme(deck["theme"])
    assets = {}

    # pictures: data-src="logo" embeds assets/images/logo.*, data-relief="rack" additionally makes the pixel source
    files = {f.stem: f for f in sorted((ROOT / "assets" / "images").glob("*")) if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".svg")}
    reliefs = set(re.findall(r'data-relief="([^"]+)"', body))
    used = set(re.findall(r'data-src="([^"]+)"', body)) | set(re.findall(r"a(?:pi)?\.(?:image|asset)\(['\"]([^'\"]+)", scenes))
    if "logo" in files:
        used.add("logo")                             # also shown while loading
    for key in sorted(used | reliefs):
        if key not in files:
            if not re.match(r"(still|slide|thumb)\d+$|model_", key):
                warn(f"no picture assets/images/{key}.* for data-src/data-relief=\"{key}\"")
            continue
        o = deck.get("images", {}).get(key, {})
        if files[key].suffix.lower() == ".svg":
            assets[key] = url(files[key].read_bytes(), "image/svg+xml")
            if key in reliefs:
                warn(f"{key}.svg cannot be a pixel relief, export it as PNG")
            continue
        im, alpha = picture(files[key], o)
        if key in used:
            assets[key] = encode(im, o.get("width", 720 if alpha else 1920), alpha, 78)
        if key in reliefs:
            assets["photo_" + key] = encode(im, o.get("width", 720 if alpha else 1600), alpha, o.get("quality", 76))
            assets["relief_" + key] = encode(im, o.get("columns", 260 if alpha else 640), alpha, 90)

    # 3D: only the models that scenes.js loads, three.js only if there is a scene
    scene_names = set(re.findall(r'data-scene="([^"]+)"', body))
    models = set(re.findall(r"\.load\(\s*['\"]([^'\"]+)", scenes))
    if scene_names:
        for m in sorted(models):
            f = ROOT / "assets" / "models" / (m + ".glb")
            if f.exists():
                assets["model_" + m] = url(f.read_bytes(), "model/gltf-binary")
            else:
                warn(f"scenes.js loads '{m}', but assets/models/{m}.glb is missing")
    for n in scene_names:
        if not re.search(r"(^|[\s{,.'\"])" + re.escape(n) + r"['\"]?\s*[:=]", scenes):
            warn(f'data-scene="{n}" has no definition in scenes.js')
    for i, sec in enumerate(re.findall(r"<section\b.*?</section>", body, flags=re.S), 1):
        t, m = re.search(r'data-transition="([^"]*)"', sec), re.search(r'data-morph="([^"]*)"', sec)
        if t and t.group(1) not in KINDS:
            warn(f"slide {i}: unknown data-transition \"{t.group(1)}\" ({', '.join(sorted(KINDS))})")
        if m and (m.group(1) not in ("wind", "stream", "vortex") or not ("data-scene" in sec or "data-relief" in sec)):
            warn(f"slide {i}: data-morph needs wind, stream or vortex and a .three or .relief on the slide")
        if len(re.findall(r'data-scene="', sec)) > 1:
            warn(f"slide {i}: only one 3D scene per slide (they share one canvas)")

    # pictures made by snapshots.py: model stills, text layers for the transitions, thumbnails for the strip
    gen = sorted((ROOT / "build").glob("*.webp"))
    for f in gen:
        assets[f.stem] = url(f.read_bytes(), "image/webp")
    if not gen:
        print("note: no slide pictures yet, transitions stay off until tools/snapshots.py has run")

    css_vars = {"bg": "bg", "bg-deep": "bgDeep", "bg2": "bg2", "bg3": "bg3", "line": "line", "line2": "line2", "text": "text", "text2": "text2", "muted": "muted", "dim": "dim",
                "accent-d": "accentD", "accent": "accent", "accent-l": "accentL", "warn": "warn"}
    t = deck["theme"]
    fonts = "".join("@font-face{font-family:\"%s\";font-weight:%s;font-style:%s;src:url(%s)}\n" % (
        f["family"], f.get("weight", 400), f.get("style", "normal"), url((ROOT / "assets" / "fonts" / f["file"]).read_bytes(), "font/" + pathlib.Path(f["file"]).suffix.lstrip("."))) for f in deck.get("fonts", []))
    root = ":root{" + "".join(f"--{k}:{th[v]};" for k, v in css_vars.items()) + "--ease:cubic-bezier(.2,.7,.2,1);" \
        + "--display:%s;--sans:%s;--mono:%s}\n" % (t.get("display", '"Segoe UI",system-ui,sans-serif'), t.get("sans", '"Segoe UI",system-ui,sans-serif'), t.get("mono", "Consolas,monospace"))
    css = fonts + root + (ENGINE / "base.css").read_text(encoding="utf-8") + "\n/* ===== slides.css ===== */\n" + (ROOT / "slides.css").read_text(encoding="utf-8")

    js = [("strings", ENGINE / "strings.js")]
    if scene_names:
        js += [("three.js r149, MIT", ENGINE / "three.min.js"), ("three.js addons, MIT", ENGINE / "three-addons.js")]
    js += [("pixel relief", ENGINE / "pixel-relief.js")]
    parts = [f"<script>/* {n} */\n{f.read_text(encoding='utf-8')}</script>" for n, f in js] + [f"<script>/* scenes */\n{scenes}</script>", f"<script>\n{(ENGINE / 'engine.js').read_text(encoding='utf-8')}</script>"]
    parts = [p[:-9].replace("</script", "<\\/script") + "</script>" for p in parts]

    public = {k: v for k, v in deck.items() if k not in ("images", "fonts", "forbidden", "file", "theme")}   # forbidden words must never end up in the file
    public["theme"] = {k: th[k] for k in ("bg", "bg3", "line", "line2", "text", "muted", "accentD", "accent", "accentL")}
    safe = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    icon = "data:image/svg+xml," + f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><rect width='16' height='16' rx='2' fill='{th['accentD']}'/><rect x='4' y='4' width='8' height='8' fill='{th['bg']}'/></svg>".replace("#", "%23").replace("<", "%3C").replace(">", "%3E").replace("'", "%27")
    fill = {"lang": deck.get("lang", "en"), "scheme": "dark" if dark else "light", "title": html.escape(deck["title"]), "icon": icon, "deck": safe(public), "css": css, "slides": slides, "assets": safe(assets), "scripts": "\n".join(parts)}
    out = re.sub(r"\{\{(\w+)\}\}", lambda m: fill[m.group(1)], (ENGINE / "shell.html").read_text(encoding="utf-8"))
    target = ROOT / deck.get("file", "presentation.html")
    target.write_text(out, encoding="utf-8")
    if not quiet:
        for k, v in sorted(assets.items(), key=lambda x: -len(x[1]))[:12]:
            print(f"  {k:22s} {len(v) // 1024:6d} KB")
    print(f"{target.name}: {len(out.encode('utf-8')) // 1024} KB, {len(re.findall('<section', body))} slides, {len(WARN)} warnings")
    return target


if __name__ == "__main__":
    main()
