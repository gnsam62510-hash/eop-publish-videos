#!/usr/bin/env python3
"""Publish one prepared job to IG (trial reel) + FB + YouTube + TikTok, one command.

Used for timed publishing: prepare the job file ahead of time, then run this at the chosen time.

Job file (JSON), paths relative to the job file's folder:
{
  "slug": "2026-12-05_im-beat",
  "video_url": "https://raw.githubusercontent.com/.../reel.mp4",
  "cover_url": "https://raw.githubusercontent.com/.../cover.png",
  "ai_generated": false,
  "platforms": ["ig", "fb", "youtube", "tiktok"],
  "ig_caption_file": "ig_caption.txt", "first_comment_file": "first_comment.txt",
  "fb_caption_file": "fb_caption.txt",
  "yt_title_file": "yt_title.txt", "yt_desc_file": "yt_desc.txt", "yt_tags_file": "yt_tags.txt",
  "tiktok_caption_file": "tiktok_caption.txt"
}
Writes <job>.result.json next to the job file after every platform; a platform already marked ok
there is skipped, so re-running the same job retries only what failed and never double-posts.
"""
import argparse, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))


def run(cmd):
    p = subprocess.run([sys.executable] + cmd, capture_output=True, text=True)
    return {"ok": p.returncode == 0, "stdout": p.stdout.strip()[-1500:], "stderr": p.stderr.strip()[-800:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--only", choices=["ig", "fb", "youtube", "tiktok"])
    ap.add_argument("--check", action="store_true", help="validate the job and run the dry-runs; post nothing")
    a = ap.parse_args()
    job = json.load(open(a.job, encoding="utf-8"))
    base = os.path.dirname(os.path.abspath(a.job))
    f = lambda k: os.path.join(base, job[k])
    rd = lambda k: open(f(k), encoding="utf-8").read().strip()
    res_path = a.job + ".result.json"
    results = json.load(open(res_path)) if os.path.exists(res_path) else {}
    want = [a.only] if a.only else job.get("platforms", ["ig", "fb", "youtube", "tiktok"])
    ai = ["--ai-generated"] if job.get("ai_generated") else []

    if a.check:
        for k in [k for k in job if k.endswith("_file")]:
            assert os.path.getsize(f(k)) > 0, k
        out = {"meta": run([HERE + "/meta_publish.py", "--video-url", "x", "--dry-run"]) if set(want) & {"ig", "fb"} else None,
               "youtube": run([HERE + "/youtube_publish.py", "--dry-run"]) if "youtube" in want else None,
               "tiktok": run([HERE + "/tiktok_publish.py", "dry-run"]) if "tiktok" in want else None}
        print(json.dumps(out, ensure_ascii=False, indent=1)); sys.exit(0 if all(v is None or v["ok"] for v in out.values()) else 1)

    for plat in want:
        if results.get(plat, {}).get("ok"):
            print(f"skip {plat}: already posted", file=sys.stderr); continue
        if plat in ("ig", "fb"):
            cmd = [HERE + "/meta_publish.py", "--video-url", job["video_url"], "--cover-url", job["cover_url"], "--only", plat] + ai
            cmd += ["--ig-caption-file", f("ig_caption_file"), "--first-comment", rd("first_comment_file")] if plat == "ig" else ["--fb-caption-file", f("fb_caption_file")]
        elif plat == "youtube":
            cmd = [HERE + "/youtube_publish.py", "--video-url", job["video_url"], "--title", rd("yt_title_file"),
                   "--description-file", f("yt_desc_file"), "--tags", rd("yt_tags_file"), "--privacy", "public"] + ai
        else:
            cmd = [HERE + "/tiktok_publish.py", "publish", "--video-url", job["video_url"], "--cover-url", job["cover_url"],
                   "--caption-file", f("tiktok_caption_file")] + ai
        results[plat] = dict(run(cmd), at=int(time.time()))
        json.dump(results, open(res_path, "w"), ensure_ascii=False, indent=1)  # save after every platform
    print(json.dumps(results, ensure_ascii=False, indent=1))
    sys.exit(0 if all(results.get(p, {}).get("ok") for p in want) else 1)


if __name__ == "__main__":
    main()
