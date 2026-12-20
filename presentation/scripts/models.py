"""Finds, fetches, checks and shrinks free 3D models.

  python -I tools/models.py search "telescope"            candidates from Poly Pizza and Poly Haven with licence and triangle count
  python -I tools/models.py get <page-url> --as telescope download into sources/, prepare to assets/models/telescope.glb, note the credit
  python -I tools/models.py inspect telescope             parts, materials, triangles, size: needed to write the scene
  python -I tools/models.py preview telescope headset     renders each model from 4 sides on the deck colour -> check/model-<name>.png
  python -I tools/models.py keep phone_a --as phone --drop phone_b   final name for the winner, rejected candidates deleted
  python -I tools/models.py shrink in.glb out.glb [--side 1024] [--tris 90000]

Only CC0 and CC BY are accepted. Credits go to sources.json; every entry must appear on the sources slide (tools/check.py compares).
"""
import argparse, base64, datetime, io, json, os, pathlib, re, shutil, struct, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODELS, RAW, NOTES = ROOT / "assets" / "models", ROOT / "sources", ROOT / "sources.json"
HOSTS = {"poly.pizza", "static.poly.pizza", "api.polyhaven.com", "polyhaven.com", "dl.polyhaven.org", "cdn.polyhaven.com"}
CACHE = RAW / ".search.json"
LIMIT = 80 * 1024 * 1024


def fetch(u):
    h = urllib.parse.urlparse(u)
    if h.scheme != "https" or h.hostname not in HOSTS:
        sys.exit(f"refused: {u} (only {', '.join(sorted(HOSTS))}; put other models into sources/ by hand and use shrink)")
    for wait in (5, 20, 60, None):                   # the sites slow down eager visitors
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (presentation builder)"}), timeout=60) as r:
                if urllib.parse.urlparse(r.geturl()).hostname not in HOSTS:
                    sys.exit(f"refused: redirect to {r.geturl()}")
                d = r.read(LIMIT + 1)
            break
        except urllib.error.HTTPError as e:
            if e.code != 429 or wait is None:
                sys.exit(f"{h.hostname} answers {e.code} ({e.reason}) for {u}" + (": too many requests, wait a few minutes" if e.code == 429 else ""))
            print(f"  {h.hostname} asks for a pause, waiting {wait} s", file=sys.stderr, flush=True)
            time.sleep(wait)
        except urllib.error.URLError as e:
            sys.exit(f"cannot reach {h.hostname}: {e.reason}")
    if len(d) > LIMIT:
        sys.exit("refused: file larger than 80 MB")
    return d


def locked(change):
    """Changes sources.json safely while several agents work at the same time."""
    lock = ROOT / ".sources.lock"
    for _ in range(200):
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
            break
        except OSError:
            if lock.exists() and time.time() - lock.stat().st_mtime > 30:
                lock.unlink(missing_ok=True)
            time.sleep(0.1)
    try:
        notes = json.loads(NOTES.read_text(encoding="utf-8")) if NOTES.exists() else {}
        change(notes)
        NOTES.write_text(json.dumps(notes, indent=2, ensure_ascii=False), encoding="utf-8")
    finally:
        lock.unlink(missing_ok=True)


# ---------------------------------------------------------------- GLB reading and writing
def read_glb(path):
    b = pathlib.Path(path).read_bytes()
    if b[:4] != b"glTF":
        sys.exit(f"{path} is not a GLB file")
    n = struct.unpack("<I", b[12:16])[0]
    j, rest = json.loads(b[20:20 + n]), b[20 + n:]
    return j, rest[8:8 + struct.unpack("<I", rest[:4])[0]] if rest else b""


def write_glb(path, j, blob):
    blob = bytes(blob) + b"\0" * (-len(blob) % 4)
    j["buffers"] = [{"byteLength": len(blob)}]
    js = json.dumps(j, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    pathlib.Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(js) + len(blob)) + struct.pack("<I4s", len(js), b"JSON") + js
                                   + struct.pack("<I4s", len(blob), b"BIN\0") + blob)


def pack_gltf(text, load):
    """A .gltf with separate files becomes one GLB."""
    j, blob, start = json.loads(text), bytearray(), []
    data = lambda u: base64.b64decode(u.split(",", 1)[1]) if u.startswith("data:") else load(u)
    for b in j["buffers"]:
        blob += b"\0" * (-len(blob) % 4)
        start.append(len(blob))
        blob += data(b["uri"])
    for v in j["bufferViews"]:
        v["byteOffset"] = v.get("byteOffset", 0) + start[v["buffer"]]
        v["buffer"] = 0
    for im in j.get("images", []):
        if "uri" in im:
            d = data(im.pop("uri"))
            blob += b"\0" * (-len(blob) % 4)
            j["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(d)})
            im.update(bufferView=len(j["bufferViews"]) - 1, mimeType="image/png" if d[:4] == b"\x89PNG" else "image/jpeg")
            blob += d
    return j, blob


def tri_count(j, p):
    return j["accessors"][p["indices"] if "indices" in p else p["attributes"]["POSITION"]]["count"] // 3


def soft_normals(v, f, degrees=35):
    """Normals per corner: average the faces within the limit angle, edges above it stay hard. Returns vertices, normals, faces."""
    import collections
    import numpy as np
    v, f = np.asarray(v, np.float64), np.asarray(f, np.int64)
    t = v[f]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    area = np.linalg.norm(n, axis=1)
    keep = area > area.max() * 1e-12
    f, n, area = f[keep], n[keep] / area[keep][:, None], area[keep]
    near = collections.defaultdict(list)
    for i, corners in enumerate(f):
        for k in corners:
            near[k].append(i)
    near, limit, res = {k: np.array(x) for k, x in near.items()}, np.cos(np.radians(degrees)), np.zeros((len(f), 3, 3))
    for i, corners in enumerate(f):
        for k in range(3):
            q = near[corners[k]]
            q = q[n[q] @ n[i] >= limit]
            w = (n[q] * area[q][:, None]).sum(0)
            res[i, k] = w / (np.linalg.norm(w) or 1)
    u, inv = np.unique(np.concatenate([v[f].reshape(-1, 3), np.round(res.reshape(-1, 3), 2)], 1), axis=0, return_inverse=True)
    m = u[:, 3:] / np.maximum(np.linalg.norm(u[:, 3:], axis=1), 1e-9)[:, None]
    return u[:, :3].astype(np.float32), m.astype(np.float32), inv.reshape(-1, 3).astype(np.uint32)


def shrink(src, dst, side=1024, tris=90000):
    """Textures to at most `side` pixels (opaque ones as JPEG), Draco unpacked, untextured meshes simplified when the model is heavy."""
    import numpy as np
    from PIL import Image
    j, blob = read_glb(src)
    views, out, new = j["bufferViews"], [], bytearray()
    prims = [p for m in j["meshes"] for p in m["primitives"]]
    total = sum(tri_count(j, p) for p in prims)
    ratio = min(1.0, tris / max(1, total))

    def raw(i):
        v = views[i]
        return blob[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]

    def add(data, **kw):
        new.extend(b"\0" * (-len(new) % 4))
        out.append({"buffer": 0, "byteOffset": len(new), "byteLength": len(data), **kw})
        new.extend(data)
        return len(out) - 1

    def accessor(a, kind, target):
        a = np.ascontiguousarray(a)
        e = {"_new": True, "bufferView": add(a.tobytes(), target=target), "componentType": 5126 if a.dtype == np.float32 else 5125, "count": a.size if kind == "SCALAR" else len(a), "type": kind}
        if kind == "VEC3":
            e.update(min=a.min(0).tolist(), max=a.max(0).tolist())
        j["accessors"].append(e)
        return len(j["accessors"]) - 1

    def read(i):
        a = j["accessors"][i]
        v = views[a["bufferView"]]
        dt = np.dtype({5126: np.float32, 5123: np.uint16, 5125: np.uint32, 5121: np.uint8}[a["componentType"]])
        k = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
        return np.ndarray((a["count"], k), dt, blob, v.get("byteOffset", 0) + a.get("byteOffset", 0), (v.get("byteStride") or k * dt.itemsize, dt.itemsize)).copy()

    for im in j.get("images", []):
        if "bufferView" not in im:
            continue
        before = raw(im["bufferView"])
        pic = Image.open(io.BytesIO(before))
        big = max(pic.size) > side
        if pic.mode == "P":
            pic = pic.convert("RGBA")
        opaque = pic.mode not in ("RGBA", "LA") or pic.getchannel("A").getextrema()[0] == 255
        pic.thumbnail((side, side), Image.LANCZOS)
        buf = io.BytesIO()
        if opaque:
            pic.convert("RGB").save(buf, "JPEG", quality=85, optimize=True)
        else:
            pic.save(buf, "PNG", optimize=True)
        if big or buf.tell() < len(before):
            im.update(mimeType="image/jpeg" if opaque else "image/png", bufferView=add(buf.getvalue()))
        else:                                        # was already small
            im["bufferView"] = add(before)

    def textured(p):                                 # many models carry UVs without using them
        return "Texture" in json.dumps(j["materials"][p["material"]]) if "material" in p else False

    kept = fixed = 0
    for p in prims:
        draco = p.get("extensions", {}).pop("KHR_draco_mesh_compression", None)
        if not p.get("extensions", True):
            del p["extensions"]
        if draco:
            import DracoPy
            d = DracoPy.decode(raw(draco["bufferView"]))
            v, f = np.asarray(d.points, np.float32), np.asarray(d.faces, np.uint32)
            uv = getattr(d, "tex_coord", None)
            uv = np.asarray(uv, np.float32).reshape(-1, 2) if uv is not None and len(uv) and textured(p) else None
        elif ratio < 1 and "indices" in p and p.get("mode", 4) == 4 and not textured(p) and not {"JOINTS_0", "COLOR_0"} & set(p["attributes"]) and "targets" not in p:
            v, f, uv = read(p["attributes"]["POSITION"]).astype(np.float32), read(p["indices"]).reshape(-1, 3).astype(np.uint32), None
        else:
            kept += tri_count(j, p)
            fixed += tri_count(j, p) if textured(p) else 0
            continue
        if uv is None:                               # weld first, otherwise nothing can be simplified
            v, inv = np.unique(np.round(v, 6), axis=0, return_inverse=True)
            f = inv.reshape(-1)[f].astype(np.uint32)
            f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
            if ratio < 1 and len(f) > 400:
                import fast_simplification
                v, f = fast_simplification.simplify(v.astype(np.float32), f.astype(np.int32), target_reduction=1 - ratio)
            v, normals, f = soft_normals(v, f)
        else:
            normals = None
        kept += len(f)
        p["attributes"] = {"POSITION": accessor(v.astype(np.float32), "VEC3", 34962)}
        if normals is not None:
            p["attributes"]["NORMAL"] = accessor(normals, "VEC3", 34962)
        else:
            p["attributes"]["TEXCOORD_0"] = accessor(uv, "VEC2", 34962)
        p["indices"] = accessor(f.reshape(-1).astype(np.uint32), "SCALAR", 34963)

    # carry over only what is still referenced
    samplers, skins = [q for an in j.get("animations", []) for q in an["samplers"]], [q for q in j.get("skins", []) if "inverseBindMatrices" in q]
    used = {p["indices"] for p in prims if "indices" in p} | {a for p in prims for a in p["attributes"].values()} | {a for p in prims for t in p.get("targets", []) for a in t.values()}
    used |= {x for q in samplers for x in (q["input"], q["output"])} | {q["inverseBindMatrices"] for q in skins}
    moved, number, acc = {}, {}, []
    for a in sorted(used):
        e = j["accessors"][a]
        if not e.pop("_new", False) and "bufferView" in e:
            v = e["bufferView"]
            if v not in moved:
                moved[v] = add(raw(v), **{k: views[v][k] for k in ("byteStride", "target") if k in views[v]})
            e["bufferView"] = moved[v]
        number[a] = len(acc)
        acc.append(e)
    for p in prims:
        if "indices" in p:
            p["indices"] = number[p["indices"]]
        p["attributes"] = {k: number[a] for k, a in p["attributes"].items()}
        for t in p.get("targets", []):
            t.update({k: number[a] for k, a in t.items()})
    for q in samplers:
        q["input"], q["output"] = number[q["input"]], number[q["output"]]
    for q in skins:
        q["inverseBindMatrices"] = number[q["inverseBindMatrices"]]
    j["accessors"], j["bufferViews"] = acc, out
    for k in ("extensionsUsed", "extensionsRequired"):
        j[k] = [x for x in j.get(k, []) if x != "KHR_draco_mesh_compression"]
        if not j[k]:
            del j[k]
    write_glb(dst, j, new)
    print(f"{pathlib.Path(dst).name}: {total} -> {kept} triangles, {pathlib.Path(src).stat().st_size // 1024} -> {pathlib.Path(dst).stat().st_size // 1024} KB")
    if ratio < 1 and kept < total:
        print("  simplified: look at the preview, thin curved parts turn angular first (then use a higher --tris)")
    if fixed > tris * 1.3:
        print("  still heavy: textured meshes are not simplified automatically (their texture would slip). Pick a lighter model or simplify it in Blender.")


# ---------------------------------------------------------------- commands
def poly_pizza(u):
    page = fetch(u).decode("utf-8", "replace")
    m = re.search(r"__SERVER_APP_STATE__ =\s+(\{.*?\})</script>", page, re.S)
    if not m:
        sys.exit("the page format changed, open the model in a browser instead")
    d = json.loads(m.group(1))["initialData"]["model"]
    return {"title": d["Title"], "author": d["Creator"]["Username"], "licence": d["Licence"], "tris": d["Tris"], "url": "https://poly.pizza/m/" + d["PublicID"],
            "glb": f"https://static.poly.pizza/{d['ResourceID']}.glb"}


def search(term):
    from concurrent.futures import ThreadPoolExecutor
    page = fetch("https://poly.pizza/search/" + urllib.parse.quote(term)).decode("utf-8", "replace")
    links = list(dict.fromkeys(re.findall(r'href="(/m/[^"]+)"', page)))[:10]
    known = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}

    def one(x):                                      # every model page is asked for only once per project
        try:
            return known.get(x) or poly_pizza("https://poly.pizza" + x)
        except (Exception, SystemExit):
            return None
    with ThreadPoolExecutor(3) as ex:
        rows = [r for r in ex.map(one, links) if r]
    known.update({"/m/" + r["url"].split("/m/")[1]: r for r in rows})
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(known), encoding="utf-8")
    print(f"Poly Pizza, '{term}':" if rows else "Poly Pizza: nothing")
    for r in rows:
        print(f"  {r['tris']:>7} tris  {r['licence']:10s} {r['title'][:34]:34s} by {r['author'][:24]:24s} {r['url']}")
    words = [re.compile(r"\b" + re.escape(w) + r"(s|es)?\b") for w in term.lower().split()]
    found = json.loads(fetch("https://api.polyhaven.com/assets?t=models"))
    hits = [(k, v) for k, v in found.items() if all(w.search(" ".join([v["name"], *v["tags"], *v["categories"]]).lower()) for w in words)]
    print("Poly Haven (all CC0, realistic, usually the best looking):" if hits else "Poly Haven: nothing")
    for k, v in hits[:12]:
        print(f"  {v.get('polycount') or 0:>7} tris  CC0        {v['name'][:34]:34s} by {', '.join(v['authors'])[:24]:24s} https://polyhaven.com/a/{k}")


def get(u, name):
    raw = RAW / name
    raw.mkdir(parents=True, exist_ok=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    h = urllib.parse.urlparse(u)
    if h.hostname == "poly.pizza":
        d = poly_pizza(u)
        load = lambda: (raw / "model.glb").write_bytes(fetch(d.pop("glb")))
    elif h.hostname == "polyhaven.com":
        key = h.path.rstrip("/").split("/")[-1]
        info = json.loads(fetch(f"https://api.polyhaven.com/info/{key}"))
        d = {"title": info["name"], "author": ", ".join(info["authors"]), "licence": "CC0", "tris": info.get("polycount"), "url": f"https://polyhaven.com/a/{key}"}

        def load():
            f = json.loads(fetch(f"https://api.polyhaven.com/files/{key}"))["gltf"]["1k"]["gltf"]
            write_glb(raw / "model.glb", *pack_gltf(fetch(f["url"]), lambda rel: fetch(f["include"][urllib.parse.unquote(rel)]["url"])))
    else:
        sys.exit("get knows poly.pizza/m/... and polyhaven.com/a/... Other sources: put the file into sources/<name>/, run shrink, add the credit to sources.json")
    if not re.fullmatch(r"CC0.*|CC[- ]BY( \d.*)?|Public Domain.*", d["licence"], re.I):
        sys.exit(f"refused: licence is '{d['licence']}', only CC0 and CC BY")
    load()
    locked(lambda notes: notes.update({name: {**d, "fetched": datetime.date.today().isoformat(), "changes": ""}}))
    print(f"\"{d['title']}\" by {d['author']}, {d['licence']}, {d['url']}")
    shrink(raw / "model.glb", MODELS / f"{name}.glb")


def keep(old, new, drop):
    """The chosen candidate gets its final name, rejected ones disappear, sources.json follows."""
    if old != new and ((MODELS / f"{new}.glb").exists() or (RAW / new).exists()):
        sys.exit(f"'{new}' already exists")
    for n in drop:
        (MODELS / f"{n}.glb").unlink(missing_ok=True)
        if n and (RAW / n).is_dir() and (RAW / n).resolve().parent == RAW.resolve():
            shutil.rmtree(RAW / n)
    if old != new:
        (MODELS / f"{old}.glb").rename(MODELS / f"{new}.glb")
        if (RAW / old).exists():
            (RAW / old).rename(RAW / new)

    def change(notes):
        for n in drop:
            notes.pop(n, None)
        if old != new and old in notes:
            notes[new] = notes.pop(old)
    locked(change)
    print(f"models now: {', '.join(sorted(f.stem for f in MODELS.glob('*.glb')))}")


def inspect(name):
    j, _ = read_glb(name if name.endswith(".glb") else MODELS / f"{name}.glb")
    mats = j.get("materials", [])
    print(f"{name}: {sum(tri_count(j, p) for m in j['meshes'] for p in m['primitives'])} triangles, {len(j.get('images', []))} textures, animations: {[a.get('name') for a in j.get('animations', [])] or 'none'}")

    def walk(i, depth):
        n, pad = j["nodes"][i], "  " * depth
        print(f"{pad}node '{n.get('name', i)}'")
        for p in j["meshes"][n["mesh"]]["primitives"] if "mesh" in n else []:
            a = j["accessors"][p["attributes"]["POSITION"]]
            size = [round(hi - lo, 3) for hi, lo in zip(a.get("max", [0] * 3), a.get("min", [0] * 3))]
            m = mats[p["material"]] if "material" in p else {}
            pbr = m.get("pbrMetallicRoughness", {})
            colour = [round(c, 2) for c in pbr.get("baseColorFactor", [1, 1, 1])[:3]]
            print(f"{pad}    {tri_count(j, p)} tris, size {size}, material '{m.get('name')}', colour {colour}{' + texture' if 'baseColorTexture' in pbr else ''}{'' if 'TEXCOORD_0' in p['attributes'] else ', no UVs'}")
        for c in n.get("children", []):
            walk(c, depth + 1)
    for i in j["scenes"][j.get("scene", 0)]["nodes"]:
        walk(i, 1)
    print("  in three.js node names lose dots and get _ for spaces: 'Cube.001' -> 'Cube001', 'Left arm' -> 'Left_arm'. Material names stay.")


PREVIEW = """async d => {
  const T = THREE; T.ColorManagement.legacyMode = false;
  const r = new T.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true }); r.setSize(1600, 900); document.body.appendChild(r.domElement);
  r.outputEncoding = T.sRGBEncoding; r.toneMapping = T.ACESFilmicToneMapping; r.setScissorTest(true);
  const s = new T.Scene(); s.environment = new T.PMREMGenerator(r).fromScene(new T.RoomEnvironment(), 0.04).texture;
  const l = new T.DirectionalLight(0xffffff, 1.6); l.position.set(4, 8, 5); s.add(l);
  const bin = Uint8Array.from(atob(d), c => c.charCodeAt(0)), g = await new Promise((a, b) => new T.GLTFLoader().parse(bin.buffer, '', a, b));
  g.scene.traverse(o => { if (o.isMesh && !o.geometry.attributes.normal) o.geometry.computeVertexNormals(); });
  const box = new T.Box3().setFromObject(g.scene), d3 = box.getSize(new T.Vector3()), flat = Math.hypot(d3.x, d3.z), k = Math.min(2.2 / (d3.y * 0.97 + flat * 0.27), 3.6 / flat);
  const h = new T.Group(); g.scene.position.sub(box.getCenter(new T.Vector3())); h.add(g.scene); h.scale.setScalar(k); s.add(h);
  const cam = new T.PerspectiveCamera(30, 16 / 9, 0.1, 50); cam.position.set(0, 1.3, 4.6); cam.lookAt(0, 0, 0);
  [0, Math.PI / 2, Math.PI, -Math.PI / 2].forEach((a, i) => { h.rotation.y = a + 0.5; const x = (i % 2) * 800, y = i < 2 ? 450 : 0; r.setViewport(x, y, 800, 450); r.setScissor(x, y, 800, 450); r.render(s, cam); });
}"""


def preview(names):
    from playwright.sync_api import sync_playwright
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    from _browser import DECK, launch
    out = ROOT / "check"
    out.mkdir(exist_ok=True)
    with sync_playwright() as p:
        b = launch(p)
        for n in names:
            f = pathlib.Path(n) if n.endswith(".glb") else MODELS / f"{n}.glb"
            pg = b.new_page(viewport={"width": 1600, "height": 900})
            pg.on("console", lambda m: m.type == "error" and print("  ", m.text))
            pg.set_content(f"<body style='margin:0;background:{DECK['theme']['bg']}'></body>")
            for x in ("three.min.js", "three-addons.js"):
                pg.add_script_tag(path=str(ROOT / "engine" / x))
            pg.evaluate(PREVIEW, base64.b64encode(f.read_bytes()).decode())
            pg.screenshot(path=str(out / f"model-{f.stem}.png"))
            print(out / f"model-{f.stem}.png", " (rotY 0.5, then +90, +180, -90 degrees)")
            pg.close()
        b.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("search").add_argument("term")
    a = sub.add_parser("get")
    a.add_argument("url")
    a.add_argument("--as", dest="name", required=True)
    a = sub.add_parser("keep")
    a.add_argument("old")
    a.add_argument("--as", dest="new", required=True)
    a.add_argument("--drop", nargs="*", default=[])
    sub.add_parser("inspect").add_argument("name")
    sub.add_parser("preview").add_argument("names", nargs="+")
    a = sub.add_parser("shrink")
    a.add_argument("src")
    a.add_argument("dst")
    a.add_argument("--side", type=int, default=1024)
    a.add_argument("--tris", type=int, default=90000)
    o = ap.parse_args()
    if o.cmd == "search":
        search(o.term)
    elif o.cmd == "get":
        get(o.url, re.sub(r"\W+", "_", o.name))
    elif o.cmd == "keep":
        keep(o.old, re.sub(r"\W+", "_", o.new), o.drop)
    elif o.cmd == "inspect":
        inspect(o.name)
    elif o.cmd == "preview":
        preview(o.names)
    else:
        shrink(o.src, o.dst, o.side, o.tris)
