"""Creates a new deck project.

  python -I <skill>/scripts/new_deck.py <folder> --title "..." [--lang de] [--name "Sam"] [--minutes 7] [--bg #101418 --text #EEF2F5 --accent #3FA7CF]

Copies the engine, the tools and the starter slides, so the project works without the skill from then on.
"""
import argparse, json, pathlib, shutil, sys

SKILL = pathlib.Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("folder")
ap.add_argument("--title", required=True)
ap.add_argument("--lang", default="en")
ap.add_argument("--name", default="", help="speaker, shown on the title slide")
ap.add_argument("--minutes", type=float, default=7)
ap.add_argument("--max", type=float, help="hard limit, default: minutes + 3")
ap.add_argument("--file", default="presentation.html")
for k in ("bg", "text", "accent"):
    ap.add_argument("--" + k)
o = ap.parse_args()
root = pathlib.Path(o.folder).resolve()
if (root / "deck.json").exists():
    sys.exit(f"{root} already contains a deck")
root.mkdir(parents=True, exist_ok=True)
shutil.copytree(SKILL / "assets" / "engine", root / "engine")
shutil.copytree(SKILL / "assets" / "starter", root, dirs_exist_ok=True)
(root / "tools").mkdir(exist_ok=True)
for f in ("_browser.py", "build.py", "snapshots.py", "check.py", "record.py", "models.py"):
    shutil.copy(SKILL / "scripts" / f, root / "tools" / f)
for d in ("assets/images", "assets/models", "assets/fonts", "sources", "build"):
    (root / d).mkdir(parents=True, exist_ok=True)
deck = json.loads((root / "deck.json").read_text(encoding="utf-8"))
num = lambda v: int(v) if v == int(v) else v
deck.update(title=o.title, lang=o.lang, name=o.name, goalMinutes=num(o.minutes), maxMinutes=num(o.max or o.minutes + 3), file=o.file)
deck["theme"].update({k: getattr(o, k) for k in ("bg", "text", "accent") if getattr(o, k)})
(root / "deck.json").write_text(json.dumps(deck, indent=2, ensure_ascii=False), encoding="utf-8")
if not (root / ".gitignore").exists():
    (root / ".gitignore").write_text("check/\n__pycache__/\n", encoding="utf-8")
print(f"created {root}\nnext: write slides.html and scenes.js, then  python -I tools/snapshots.py  (builds and photographs), then  python -I tools/check.py")
