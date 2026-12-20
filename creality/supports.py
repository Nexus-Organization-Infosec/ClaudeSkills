"""Support suggestion: find the parts of a model that will print in mid-air without supports.

Like Creality Print's support hint, but with the positions spelled out so a person or an agent can look before
deciding. Pure Python (Pillow only for the optional preview).

  overhang  - downward-facing surface flatter than the threshold angle (measured from the horizontal)
  bridge    - nearly flat downward surface that is narrow in one direction: usually prints fine without support
  floating  - a point that is lower than everything around it but above the bed: the print would start in the air
"""
from __future__ import annotations

import math
from collections import defaultdict


def _key(p, q=1000.0):
    return (round(p[0] * q), round(p[1] * q), round(p[2] * q))


class _DSU:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, a):
        p = self.p
        while p[a] != a:
            p[a] = p[p[a]]
            a = p[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def analyze(tris: list, threshold_deg: float = 30.0, min_area: float = 3.0, bridge_max: float = 30.0,
            bed_tol: float = 0.15, small_max: float = 3.0) -> dict:
    """Return {needs_supports, regions[...], floating[...], summary, ...}. Coordinates are the model's own (mm)."""
    if not tris:
        return {"needs_supports": False, "regions": [], "floating": [], "summary": "empty model"}
    zmin = min(min(a[2], b[2], c[2]) for a, b, c in tris)
    zmax = max(max(a[2], b[2], c[2]) for a, b, c in tris)
    flagged, info = [], {}
    for i, (a, b, c) in enumerate(tris):
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln == 0 or nz >= 0:
            continue
        nz /= ln
        # slope of the surface from the horizontal: 0 = flat ceiling, 90 = vertical wall
        slope = math.degrees(math.acos(min(1.0, -nz)))
        if slope > threshold_deg:  # steep enough to print on its own
            continue
        if max(a[2], b[2], c[2]) <= zmin + bed_tol:  # lying on the bed
            continue
        flagged.append(i)
        info[i] = (ln / 2.0, slope)
    # group flagged faces that share a vertex
    vmap = defaultdict(list)
    for idx, i in enumerate(flagged):
        for p in tris[i]:
            vmap[_key(p)].append(idx)
    dsu = _DSU(len(flagged))
    for members in vmap.values():
        for m in members[1:]:
            dsu.union(members[0], m)
    groups = defaultdict(list)
    for idx in range(len(flagged)):
        groups[dsu.find(idx)].append(flagged[idx])
    # edges -> faces, to see what each region hangs on
    edge_faces = defaultdict(list)
    for i, (a, b, c) in enumerate(tris):
        ka, kb, kc = _key(a), _key(b), _key(c)
        for e in ((ka, kb), (kb, kc), (kc, ka)):
            edge_faces[(min(e), max(e))].append(i)

    def anchored_fraction(faces: list):
        """(share of the region's outline that rests on a wall going down, outline length in mm)."""
        fs = set(faces)
        total = anchored = 0.0
        for i in faces:
            a, b, c = tris[i]
            pts = {_key(a): a, _key(b): b, _key(c): c}
            ks = list(pts)
            if len(ks) < 3:  # sliver whose corners round to the same point
                continue
            for u, v in ((ks[0], ks[1]), (ks[1], ks[2]), (ks[2], ks[0])):
                others = [j for j in edge_faces[(min(u, v), max(u, v))] if j not in fs]
                if not others:
                    continue  # inner edge of the region
                pu, pv = pts[u], pts[v]
                length = math.dist(pu, pv)
                total += length
                ez = (pu[2] + pv[2]) / 2
                for j in others:
                    third = [p for p in tris[j] if _key(p) not in (u, v)]
                    if third and third[0][2] < ez - 0.05:  # the neighbour goes down: a wall holds this edge
                        anchored += length
                        break
        return (anchored / total if total else 0.0), total

    regions = []
    for faces in groups.values():
        area = sum(info[i][0] for i in faces)
        if area < min_area:
            continue
        cx = cy = cz = 0.0
        xs, ys, zs = [], [], []
        for i in faces:
            a, b, c = tris[i]
            w = info[i][0]
            cx += w * (a[0] + b[0] + c[0]) / 3
            cy += w * (a[1] + b[1] + c[1]) / 3
            cz += w * (a[2] + b[2] + c[2]) / 3
            for p in (a, b, c):
                xs.append(p[0])
                ys.append(p[1])
                zs.append(p[2])
        min_slope = min(info[i][1] for i in faces)
        w, d = max(xs) - min(xs), max(ys) - min(ys)
        held, outline = anchored_fraction(faces)
        # average width of the area (2 x area / outline): a 1.5 mm rim stays thin even inside an 80 mm bounding box
        width = 2 * area / outline if outline else min(w, d)
        flat = min_slope < 5 and max(zs) - min(zs) < 0.5
        if width <= small_max:
            kind = "small"      # a narrow ledge / rim: prints fine without support
        elif flat and min(min(w, d), 2 * width) <= bridge_max and held >= 0.3:
            kind = "bridge"     # spans between walls: a good part of its outline rests on walls
        else:
            kind = "overhang"
        regions.append({
            "kind": kind, "area_mm2": round(area, 1), "center": [round(cx / area, 1), round(cy / area, 1), round(cz / area, 1)],
            "bbox": [round(min(xs), 1), round(min(ys), 1), round(min(zs), 1), round(max(xs), 1), round(max(ys), 1), round(max(zs), 1)],
            "height_above_bed": round(min(zs) - zmin, 1), "flattest_deg": round(min_slope, 1),
            "anchored_pct": round(held * 100), "width_mm": round(width, 1), "faces": faces,
        })
    regions.sort(key=lambda r: ({"overhang": 0, "bridge": 1}.get(r["kind"], 2), -r["area_mm2"]))
    for n, r in enumerate(regions, 1):
        r["id"] = n
    # points that start a print in mid-air: local minima of the surface above the bed
    nbrs = defaultdict(set)
    pos = {}
    faces_down = defaultdict(lambda: True)  # every face around the vertex points down
    for a, b, c in tris:
        ka, kb, kc = _key(a), _key(b), _key(c)
        pos[ka], pos[kb], pos[kc] = a, b, c
        nbrs[ka].update((kb, kc))
        nbrs[kb].update((ka, kc))
        nbrs[kc].update((ka, kb))
        ux, uy = b[0] - a[0], b[1] - a[1]
        vx, vy = c[0] - a[0], c[1] - a[1]
        nz = ux * vy - uy * vx
        uz, vz = b[2] - a[2], c[2] - a[2]
        nl = math.sqrt((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + nz * nz)
        if nl and nz / nl > -0.1:
            for k in (ka, kb, kc):
                faces_down[k] = False
    floating = []
    for k, ns in nbrs.items():
        z = pos[k][2]
        if z <= zmin + max(bed_tol, 0.3) or not ns:
            continue
        if faces_down[k] and all(pos[n][2] > z + 1e-6 for n in ns):
            floating.append([round(pos[k][0], 1), round(pos[k][1], 1), round(z, 1)])
    floating.sort(key=lambda p: p[2])
    real = [r for r in regions if r["kind"] == "overhang"]
    needs = bool(real or floating)
    if needs:
        parts = []
        if real:
            big = real[0]
            parts.append(f"{len(real)} overhang area{'s' if len(real) > 1 else ''} "
                         f"(largest {big['area_mm2']:.0f} mm² at x={big['center'][0]:.0f} y={big['center'][1]:.0f} "
                         f"z={big['center'][2]:.0f}, {big['flattest_deg']:.0f}° from flat)")
        if floating:
            parts.append(f"{len(floating)} point{'s' if len(floating) > 1 else ''} starting in mid-air "
                         f"(lowest at z={floating[0][2]:.0f})")
        summary = "Supports suggested: " + " and ".join(parts)
    else:
        bridges = [r for r in regions if r["kind"] == "bridge"]
        small = [r for r in regions if r["kind"] == "small"]
        extra = []
        if bridges:
            extra.append(f"{len(bridges)} short bridge{'s' if len(bridges) > 1 else ''}")
        if small:
            extra.append(f"{len(small)} small ledge{'s' if len(small) > 1 else ''}")
        summary = "No supports needed" + (f" ({', '.join(extra)}, they print fine on their own)" if extra else "")
    return {"needs_supports": needs, "threshold_deg": threshold_deg, "regions": regions, "floating": floating[:50],
            "summary": summary, "model_height": round(zmax - zmin, 1), "coordinates": "model (mm), z from the lowest point"}


def public(result: dict) -> dict:
    """The analysis without the per-face index lists (for JSON output)."""
    out = dict(result)
    out["regions"] = [{k: v for k, v in r.items() if k != "faces"} for r in result.get("regions", [])]
    return out


def render(tris: list, result: dict, size: int = 600) -> bytes:
    """PNG: the model in charcoal, overhangs orange, bridges yellow, floating points red, regions numbered."""
    import io
    import creality as C
    from PIL import Image, ImageDraw, ImageFont  # type: ignore

    mark = {}
    for r in result.get("regions", []):
        col = (255, 140, 30) if r["kind"] == "overhang" else (235, 200, 60)
        for i in r["faces"]:
            mark[i] = col
    faces, (x0, y0, x1, y1) = C._project(tris, (0, 0, 0))
    # _project drops back faces, so project the flagged ones (seen from below they would be culled) separately
    margin = 0.08
    scale = size * (1 - 2 * margin) / max(x1 - x0, y1 - y0, 1e-6)
    ox = (size - (x1 - x0) * scale) / 2 - x0 * scale
    oy = (size - (y1 - y0) * scale) / 2 - y0 * scale
    ss = 2
    img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    faces.sort(key=lambda f: -f[0])
    for _, pts, rgb in faces:
        d.polygon([((x * scale + ox) * ss, (y * scale + oy) * ss) for x, y in pts], fill=rgb + (255,))
    # overlay the flagged faces (including ones facing away), drawn translucent so they show through
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    proj = _projector()
    for i, col in mark.items():
        pts = [proj(p) for p in tris[i]]
        od.polygon([((x * scale + ox) * ss, (y * scale + oy) * ss) for x, y in pts], fill=col + (170,))
    for p in result.get("floating", [])[:30]:
        x, y = proj(p)
        cx, cy = (x * scale + ox) * ss, (y * scale + oy) * ss
        od.ellipse([cx - 7 * ss, cy - 7 * ss, cx + 7 * ss, cy + 7 * ss], fill=(230, 40, 40, 230))
    img = Image.alpha_composite(img, over)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arialbd.ttf", 15 * ss)
    except OSError:
        font = ImageFont.load_default()
    placed = []
    for r in result.get("regions", [])[:20]:
        x, y = proj(r["center"])
        cx, cy = (x * scale + ox) * ss, (y * scale + oy) * ss
        for _ in range(12):  # nudge labels apart so neighbouring areas stay readable
            clash = [p for p in placed if (p[0] - cx) ** 2 + (p[1] - cy) ** 2 < (28 * ss) ** 2]
            if not clash:
                break
            px, py = clash[0]
            dx, dy = cx - px, cy - py
            n = max(1e-6, (dx * dx + dy * dy) ** 0.5)
            cx, cy = (cx + 14 * ss * dx / n, cy + 14 * ss * dy / n) if n > 1 else (cx + 20 * ss, cy + 6 * ss)
        placed.append((cx, cy))
        d.ellipse([cx - 13 * ss, cy - 13 * ss, cx + 13 * ss, cy + 13 * ss], fill=(255, 255, 255, 235), outline=(30, 30, 30, 255), width=2 * ss)
        d.text((cx, cy), str(r["id"]), fill=(20, 20, 20, 255), font=font, anchor="mm")
    img = img.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _projector():
    """Same camera as creality._project, for single points."""
    cam = (-1.0, -1.25, 1.05)
    ln = math.sqrt(sum(c * c for c in cam))
    fwd = tuple(-c / ln for c in cam)
    right = (fwd[1], -fwd[0], 0.0)
    rl = math.hypot(right[0], right[1])
    right = (right[0] / rl, right[1] / rl, 0.0)
    up = (right[1] * fwd[2] - right[2] * fwd[1], right[2] * fwd[0] - right[0] * fwd[2], right[0] * fwd[1] - right[1] * fwd[0])

    def proj(p):
        return (p[0] * right[0] + p[1] * right[1] + p[2] * right[2], -(p[0] * up[0] + p[1] * up[1] + p[2] * up[2]))
    return proj
