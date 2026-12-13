#!/usr/bin/env python3
"""Put an item into the GitHub Actions publishing queue (run by Claude when scheduling; posting needs no Claude).

  python3 tools/stage.py video /mnt/project-files/發佈/jobs/<slug> --at "2026-12-14 12:00"
      copies job.json + caption files into <repo>/<slug>/ (reel.mp4 and cover.png must already be there)
  python3 tools/stage.py carousel <pack folder with carousel_XX.png + ig_caption.txt> --at "2026-12-14 21:00" \
      --ai-images yes|no [--slug 2026-12-14_ig-xxx]
      converts the PNG slides to JPEG (the IG API only takes JPEG) into <repo>/<slug>/
  python3 tools/stage.py move <slug> --at "2026-12-15 18:00"      change the time of a queued item
  python3 tools/stage.py cancel <slug>                            take an item out of the queue (deletes the folder)
Then validate (python3 tools/scheduler.py validate), git add, commit and push to main.
Times are Taipei time. The robot posts within ~10–20 minutes after the time.
"""
import argparse, glob, json, os, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from scheduler import parse_time  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["video", "carousel", "move", "cancel"])
    ap.add_argument("src")
    ap.add_argument("--at")
    ap.add_argument("--ai-images", choices=["yes", "no"])
    ap.add_argument("--slug")
    a = ap.parse_args()
    if a.kind != "cancel":
        parse_time(a.at or "")
    if a.kind == "cancel":
        shutil.rmtree(os.path.join(ROOT, a.src)); print("removed", a.src); return
    if a.kind == "move":
        jp = os.path.join(ROOT, a.src, "job.json"); job = json.load(open(jp, encoding="utf-8"))
        job["publish_at"] = a.at
        json.dump(job, open(jp, "w"), ensure_ascii=False, indent=1); print(a.src, "->", a.at); return
    src = os.path.abspath(a.src)
    if a.kind == "video":
        job = json.load(open(os.path.join(src, "job.json"), encoding="utf-8"))
        slug = job["slug"]; dst = os.path.join(ROOT, slug); os.makedirs(dst, exist_ok=True)
        for k in [k for k in job if k.endswith("_file")]:
            shutil.copy(os.path.join(src, job[k]), os.path.join(dst, job[k]))
        job["publish_at"] = a.at
        job.pop("allow_late", None)
    else:
        from PIL import Image
        if not a.ai_images:
            sys.exit("--ai-images yes|no is required for carousels")
        slug = a.slug or os.path.basename(src.rstrip("/")); dst = os.path.join(ROOT, slug); os.makedirs(dst, exist_ok=True)
        imgs = []
        for p in sorted(glob.glob(os.path.join(src, "carousel_*.png"))):
            name = os.path.basename(p)[:-4] + ".jpg"
            Image.open(p).convert("RGB").save(os.path.join(dst, name), quality=92); imgs.append(name)
        shutil.copy(os.path.join(src, "ig_caption.txt"), os.path.join(dst, "ig_caption.txt"))
        job = {"slug": slug, "kind": "carousel", "images": imgs, "ig_caption_file": "ig_caption.txt",
               "ai_images": a.ai_images == "yes", "publish_at": a.at}
    json.dump(job, open(os.path.join(dst, "job.json"), "w"), ensure_ascii=False, indent=1)
    print("staged", slug, "at", a.at)


if __name__ == "__main__":
    main()
