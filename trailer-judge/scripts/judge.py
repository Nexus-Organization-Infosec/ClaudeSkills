"""trailer-judge: cut a trailer (or a folder of clips) into numbered windows, show them as badges, record keep / throw /
replace decisions, and re-cut the trailer from them.

  python judge.py split  <video.mp4 | clip_folder> [--len 5] [--out DIR]   -> DIR/state.json, windows/, strips/, review.html
  python judge.py decide <DIR> <window#> keep|throw|replace|remake|pending [--clip PATH] [--note TEXT]
  python judge.py status <DIR>
  python judge.py cut    <DIR> [--out NAME.mp4] [--fit trim|full] [--bed AUDIO]   -> re-cut trailer (H.264 + AAC)

Needs ffmpeg/ffprobe on PATH; Pillow for the badge strips (falls back to plain strips without it).
"""
import argparse
import html
import json
import os
import subprocess
import sys

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi")


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"command failed: {' '.join(cmd[:6])} ...\n{r.stderr[-1500:]}")
    return r.stdout


def probe(path):
    j = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        sys.exit(f"no video stream in {path}")
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    return dict(dur=float(j["format"]["duration"]), w=int(v["width"]), h=int(v["height"]), fps=round(fps, 3) or 30.0,
                audio=any(s["codec_type"] == "audio" for s in j["streams"]))


def tc(t):
    return f"{int(t // 60)}:{t % 60:04.1f}".replace(".0", "") if t % 1 else f"{int(t // 60)}:{int(t % 60):02d}"


def strip(src, t0, length, out, badge):
    """4 frames across the window, tiled 4x1, with a badge in the corner."""
    tmp = out + ".tmp.png"
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t0:.3f}", "-t", f"{length:.3f}", "-i", src,
         "-vf", f"fps={4 / max(length, 0.1):.4f},scale=360:-2,tile=4x1", "-frames:v", "1", tmp])
    try:
        from PIL import Image, ImageDraw, ImageFont
        im = Image.open(tmp).convert("RGB")
        d = ImageDraw.Draw(im)
        try:
            f = ImageFont.truetype("arial.ttf", 22)
        except OSError:
            f = ImageFont.load_default()
        x1, y1, x2, y2 = d.textbbox((0, 0), badge, font=f)
        d.rounded_rectangle([8, 8, 8 + (x2 - x1) + 20, 8 + (y2 - y1) + 14], radius=8, fill=(229, 72, 63))
        d.text((18, 13 - y1), badge, fill="white", font=f)
        im.save(out)
        os.remove(tmp)
    except ImportError:
        os.replace(tmp, out)


def save(d, st):
    json.dump(st, open(os.path.join(d, "state.json"), "w", encoding="utf-8"), indent=1)
    write_html(d, st)


def load(d):
    p = os.path.join(d, "state.json")
    if not os.path.exists(p):
        sys.exit(f"no state.json in {d}: run split first")
    return json.load(open(p, encoding="utf-8"))


COL = {"keep": "#3ddc84", "throw": "#e5483f", "replace": "#f0b429", "remake": "#b48cff", "pending": "#78b4ff", None: "#55585e"}


def write_html(d, st):
    cards = []
    for w in st["windows"]:
        dec = w.get("decision")
        label = {"keep": "KEEP", "throw": "THROW", "replace": "REPLACE", "pending": "REPLACE (clip coming)", "remake": "REMAKE (improve this shot)"}.get(dec, "not judged")
        extra = f"<div class='rep'>replacement: {html.escape(os.path.basename(w['replacement']))}</div>" if w.get("replacement") else ""
        note = f"<div class='note'>{html.escape(w['note'])}</div>" if w.get("note") else ""
        cards.append(f"""<div class="card"><div class="top"><span class="badge">{w['i']}</span><span class="tc">{tc(w['t0'])} – {tc(w['t1'])}</span>
<span class="dec" style="background:{COL.get(dec)}">{label}</span></div>
<video src="windows/{os.path.basename(w['clip'])}" controls loop muted preload="metadata"></video>
<img src="strips/{os.path.basename(w['strip'])}">{extra}{note}</div>""")
    page = f"""<!doctype html><meta charset="utf-8"><title>trailer-judge · {html.escape(os.path.basename(st['source']))}</title>
<style>body{{margin:0;background:#141517;color:#d8d6d0;font:14px "Segoe UI",system-ui,sans-serif}}h1{{font-size:18px;margin:16px 22px 4px}}
.sub{{margin:0 22px 10px;color:#9a978f}}.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:14px;padding:8px 22px 30px}}
.card{{background:#1c1d20;border:1px solid #2b2d31;border-radius:6px;padding:10px}}.top{{display:flex;align-items:center;gap:10px;margin-bottom:8px}}
.badge{{background:#e5483f;color:#fff;font-weight:700;border-radius:8px;padding:2px 9px}}.tc{{font-variant-numeric:tabular-nums}}
.dec{{margin-left:auto;color:#111;font-weight:700;font-size:12px;border-radius:10px;padding:2px 9px}}video,img{{width:100%;display:block;border-radius:4px}}
img{{margin-top:6px}}.rep,.note{{margin-top:6px;color:#f0b429;font-size:13px}}.note{{color:#9a978f}}</style>
<h1>trailer-judge · {html.escape(os.path.basename(st['source']))}</h1>
<div class="sub">{len(st['windows'])} windows of {st['len']} s · {st['w']}x{st['h']} @ {st['fps']} fps · keep {sum(w.get('decision') == 'keep' for w in st['windows'])},
throw {sum(w.get('decision') == 'throw' for w in st['windows'])}, replace {sum(w.get('decision') in ('replace', 'pending') for w in st['windows'])}, remake {sum(w.get('decision') == 'remake' for w in st['windows'])},
open {sum(not w.get('decision') for w in st['windows'])}</div><div class="grid">{''.join(cards)}</div>"""
    open(os.path.join(d, "review.html"), "w", encoding="utf-8").write(page)


def cmd_split(a):
    src = os.path.abspath(a.src)
    d = os.path.abspath(a.out or (os.path.splitext(src)[0] + "_judge" if os.path.isfile(src) else src.rstrip("/\\") + "_judge"))
    for sub in ("windows", "strips"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    wins, t = [], 0.0
    if os.path.isdir(src):                                     # folder of candidate clips: each clip is one window
        files = sorted(f for f in os.listdir(src) if f.lower().endswith(VIDEO_EXT))
        if not files:
            sys.exit(f"no video files in {src}")
        meta = probe(os.path.join(src, files[0]))
        for i, f in enumerate(files, 1):
            p = probe(os.path.join(src, f))
            clip = os.path.join(d, "windows", f"w{i:02d}{os.path.splitext(f)[1]}")
            run(["ffmpeg", "-y", "-v", "error", "-i", os.path.join(src, f), "-c", "copy", clip])
            wins.append(dict(i=i, t0=round(t, 3), t1=round(t + p["dur"], 3), clip=clip, src_file=f))
            t += p["dur"]
    else:
        meta = probe(src)
        n = 0
        while t < meta["dur"] - 0.05:
            n += 1
            t1 = min(t + a.len, meta["dur"])
            clip = os.path.join(d, "windows", f"w{n:02d}.mp4")
            cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-t", f"{t1 - t:.3f}", "-i", src, "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "18", "-pix_fmt", "yuv420p"]
            cmd += ["-c:a", "aac", "-b:a", "192k"] if meta["audio"] else ["-an"]
            run(cmd + [clip])
            wins.append(dict(i=n, t0=round(t, 3), t1=round(t1, 3), clip=clip))
            t = t1
    for w in wins:
        w["strip"] = os.path.join(d, "strips", f"w{w['i']:02d}.png")
        strip(w["clip"], 0, w["t1"] - w["t0"], w["strip"], f"{w['i']} · {tc(w['t0'])}–{tc(w['t1'])}")
        w["decision"] = None
    st = dict(source=src, len=a.len, w=meta["w"], h=meta["h"], fps=meta["fps"], windows=wins, round=1)
    save(d, st)
    print(f"{len(wins)} windows -> {d}\\review.html")
    for w in wins:
        print(f"  {w['i']:2d}  {tc(w['t0'])}-{tc(w['t1'])}  {w['strip']}")


def cmd_decide(a):
    st = load(a.dir)
    w = next((x for x in st["windows"] if x["i"] == a.n), None)
    if w is None:
        sys.exit(f"no window {a.n} (1..{len(st['windows'])})")
    if a.decision == "replace" and not a.clip:
        sys.exit("replace needs --clip PATH (use 'pending' while the clip is being made)")
    if a.clip and not os.path.exists(a.clip):
        sys.exit(f"replacement clip not found: {a.clip}")
    w["decision"] = a.decision
    w["replacement"] = os.path.abspath(a.clip) if a.clip else w.get("replacement") if a.decision in ("replace", "pending", "remake") else None
    if a.note:
        w["note"] = a.note
    save(a.dir, st)
    print(f"window {a.n} ({tc(w['t0'])}-{tc(w['t1'])}): {a.decision}" + (f" <- {w['replacement']}" if w.get("replacement") else ""))


def cmd_status(a):
    st = load(a.dir)
    for w in st["windows"]:
        print(f"{w['i']:2d}  {tc(w['t0']):>6}-{tc(w['t1']):<6} {w.get('decision') or '-':8s} {os.path.basename(w.get('replacement') or '')}")
    open_ = [w["i"] for w in st["windows"] if not w.get("decision")]
    pend = [w["i"] for w in st["windows"] if w.get("decision") in ("pending", "remake")]
    print(f"open: {open_ or 'none'}   replacement clips still missing: {pend or 'none'}")


def norm(src, start, dur, st, out, has_audio):
    """Re-encode one piece to the trailer's size / fps / audio format so the pieces concat cleanly."""
    W, H, F = st["w"], st["h"], st["fps"]
    vf = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,fps={F},format=yuv420p,setsar=1"
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", src]
    if not has_audio:
        cmd += ["-f", "lavfi", "-t", f"{dur if dur else probe(src)['dur']:.3f}", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a"]
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-shortest", out]
    run(cmd)


def cmd_cut(a):
    a.dir = os.path.abspath(a.dir)
    st = load(a.dir)
    pend = [w["i"] for w in st["windows"] if w.get("decision") in ("pending", "remake")]
    if pend:
        sys.exit(f"windows {pend} wait for their replacement clip: decide them replace --clip PATH (or keep / throw) first")
    open_ = [w["i"] for w in st["windows"] if not w.get("decision")]
    if open_:                                                  # the owner decides every window; nothing is assumed
        sys.exit(f"windows {open_} have no decision from the owner yet: ask about them first (nothing was cut)")
    tmpd = os.path.join(a.dir, "cut_tmp")
    os.makedirs(tmpd, exist_ok=True)
    parts = []
    for w in st["windows"]:
        dec = w.get("decision") or "keep"
        if dec == "throw":
            continue
        out = os.path.join(tmpd, f"p{w['i']:02d}.mp4")
        if dec == "keep":
            norm(w["clip"], None, None, st, out, probe(w["clip"])["audio"])
        else:
            rp = probe(w["replacement"])
            dur = None if a.fit == "full" else min(rp["dur"], w["t1"] - w["t0"])
            norm(w["replacement"], 0.0 if dur else None, dur, st, out, rp["audio"])
        parts.append(out)
    if not parts:
        sys.exit("every window was thrown: nothing to cut")
    lst = os.path.join(tmpd, "list.txt")
    open(lst, "w").write("".join(f"file '{os.path.abspath(p).replace(os.sep, '/')}'\n" for p in parts))
    out = os.path.abspath(a.out or os.path.join(a.dir, f"trailer_round{st.get('round', 1)}.mp4"))
    if a.bed:                                                  # one continuous soundtrack under the new edit instead of per-window audio
        joined = os.path.join(tmpd, "joined.mp4")
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])
        run(["ffmpeg", "-y", "-v", "error", "-i", joined, "-i", a.bed, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
             "-b:a", "192k", "-shortest", out])
    else:
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out])
    p = probe(out)
    st["round"] = st.get("round", 1) + 1
    st.setdefault("cuts", []).append(dict(out=out, dur=round(p["dur"], 2), parts=len(parts)))
    save(a.dir, st)
    print(f"cut -> {out}  ({p['dur']:.2f} s, {len(parts)} pieces, {p['w']}x{p['h']})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("split"); s.add_argument("src"); s.add_argument("--len", type=float, default=5.0); s.add_argument("--out")
    s = sp.add_parser("decide"); s.add_argument("dir"); s.add_argument("n", type=int)
    s.add_argument("decision", choices=["keep", "throw", "replace", "remake", "pending"]); s.add_argument("--clip"); s.add_argument("--note")
    s = sp.add_parser("status"); s.add_argument("dir")
    s = sp.add_parser("cut"); s.add_argument("dir"); s.add_argument("--out"); s.add_argument("--fit", choices=["trim", "full"], default="trim")
    s.add_argument("--bed")
    a = ap.parse_args()
    {"split": cmd_split, "decide": cmd_decide, "status": cmd_status, "cut": cmd_cut}[a.cmd](a)


if __name__ == "__main__":
    main()
