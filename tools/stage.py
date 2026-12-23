#!/usr/bin/env python3
"""Put an item into the GitHub Actions publishing queue (run by Claude when scheduling; posting needs no Claude).

  python3 tools/stage.py video /mnt/project-files/發佈/jobs/<slug> --at "2026-12-14 12:00"
      copies job.json + caption files into <repo>/<slug>/ (reel.mp4 and cover.png must already be there)
  python3 tools/stage.py carousel <pack folder with carousel_XX.png + ig_caption.txt> --at "2026-12-14 21:00" \
      --ai-images yes|no [--slug 2026-12-14_ig-xxx] [--platforms ig,fb,tiktok]
      converts the PNG slides to JPEG (the IG API only takes JPEG) into <repo>/<slug>/
      default platforms: ig, plus fb / tiktok when the pack has fb_caption.txt / tiktok_caption.txt + tiktok_title.txt
  python3 tools/stage.py story <slug> --at "2026-12-24 20:00" --images question.png answer.png
      IG stories (posted in the given order, IG only); PNG is converted to JPEG into <repo>/<slug>/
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
    ap.add_argument("kind", choices=["video", "carousel", "story", "move", "cancel"])
    ap.add_argument("src")
    ap.add_argument("--at")
    ap.add_argument("--ai-images", choices=["yes", "no"])
    ap.add_argument("--slug")
    ap.add_argument("--platforms", help="carousel only, e.g. ig,fb,tiktok")
    ap.add_argument("--images", nargs="+", help="story only: image files in posting order")
    a = ap.parse_args()
    if a.kind != "cancel":
        parse_time(a.at or "")
    if a.kind == "cancel":
        shutil.rmtree(os.path.join(ROOT, a.src)); print("removed", a.src); return
    if a.kind == "move":
        jp = os.path.join(ROOT, a.src, "job.json"); job = json.load(open(jp, encoding="utf-8"))
        job["publish_at"] = a.at
        json.dump(job, open(jp, "w"), ensure_ascii=False, indent=1); print(a.src, "->", a.at); return
    if a.kind == "story":
        from PIL import Image
        slug = a.src; dst = os.path.join(ROOT, slug); os.makedirs(dst, exist_ok=True)
        imgs = []
        for n, p in enumerate(a.images, 1):
            im = Image.open(p).convert("RGB")
            if im.size != (1080, 1920):
                sys.exit(f"{p}: story images must be 1080x1920, got {im.size}")
            im.save(os.path.join(dst, f"story_{n}.jpg"), quality=92); imgs.append(f"story_{n}.jpg")
        json.dump({"slug": slug, "kind": "story", "images": imgs, "platforms": ["ig"], "publish_at": a.at},
                  open(os.path.join(dst, "job.json"), "w"), ensure_ascii=False, indent=1)
        print("staged", slug, "at", a.at); return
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
        has = lambda n: os.path.exists(os.path.join(src, n))
        plats = a.platforms.split(",") if a.platforms else (
            ["ig"] + (["fb"] if has("fb_caption.txt") else []) + (["tiktok"] if has("tiktok_caption.txt") and has("tiktok_title.txt") else []))
        job = {"slug": slug, "kind": "carousel", "images": imgs, "ig_caption_file": "ig_caption.txt",
               "ai_images": a.ai_images == "yes", "platforms": plats, "publish_at": a.at}
        for plat, files in (("fb", ["fb_caption.txt"]), ("tiktok", ["tiktok_caption.txt", "tiktok_title.txt"])):
            if plat in plats:
                for n in files:
                    shutil.copy(os.path.join(src, n), os.path.join(dst, n))
                job[f"{plat}_caption_file"] = files[0]
        if "tiktok" in plats:
            job["tiktok_title_file"] = "tiktok_title.txt"
        # 替代文字（選填）：素材包裡有 alt_texts.txt 就帶上，一行一張圖，行數要跟圖片一樣多
        if has("alt_texts.txt"):
            alts = [l.strip() for l in open(os.path.join(src, "alt_texts.txt"), encoding="utf-8").read().splitlines() if l.strip()]
            if len(alts) != len(imgs):
                sys.exit(f"alt_texts.txt 有 {len(alts)} 行，圖片有 {len(imgs)} 張，要一樣多")
            job["alt_texts"] = alts
    json.dump(job, open(os.path.join(dst, "job.json"), "w"), ensure_ascii=False, indent=1)
    print("staged", slug, "at", a.at)


if __name__ == "__main__":
    main()
