#!/usr/bin/env python3
"""Timed publisher that runs on GitHub Actions (no Claude involved).

Every queued item is a folder at the repo root with a job.json that has "publish_at":
  video:    <slug>/job.json  (same format as publish_all.py) + reel.mp4 + cover.png + caption files
  carousel: <slug>/job.json  {"kind": "carousel", "images": ["carousel_01.jpg", ...],
                              "ig_caption_file": "ig_caption.txt", "ai_images": true|false,
                              "alt_texts": ["one sentence per image", ...],  (optional; IG only)
                              "platforms": ["ig", "fb", "tiktok"],          (default ["ig"])
                              "fb_caption_file": "fb_caption.txt",
                              "tiktok_caption_file": "tiktok_caption.txt", "tiktok_title_file": "tiktok_title.txt"}
  story:    <slug>/job.json  {"kind": "story", "images": ["story_1.jpg", "story_2.jpg"]}
                             IG stories, posted in this order (IG only; the API cannot add link stickers)
  "publish_at": "2026-12-14 12:00"   (Taipei time)

Commands:
  run       post every item whose time has come (the workflow calls it every 5 minutes)
  due       exit 0 if anything is due (cheap check before run)
  validate  check every queued item (files present, brand rules) without posting
  check     validate + connection dry-runs for Meta, YouTube and TikTok

After a successful post: posted/<slug>.json gets the links, the item folder is deleted.
After a failure: <slug>/FAILED.json is written (the item is never retried automatically, so nothing is
posted twice), a GitHub issue is opened (GitHub e-mails the owner) and the run is marked failed.

The robot's own checkout is slim (publish.yml, sparse-checkout): the films and pictures stay on GitHub, and those of one
item are fetched by bring() when its time has come. A normal full clone works as before.
"""
import datetime as dt, glob, json, os, re, subprocess, sys, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
RAW = "https://raw.githubusercontent.com/gnsam62510-hash/eop-publish-videos/main/"
TPE = dt.timezone(dt.timedelta(hours=8))
LATE_LIMIT_H = 3          # more than 3 h late (e.g. GitHub outage) -> don't post, ask a human
VIDEO_PLATFORMS = {"ig", "fb", "youtube", "tiktok"}
IG_AI_SERIES = {"pov-listening"}  # AI 產生畫面但 Alex 同意上 IG 的系列
CAROUSEL_PLATFORMS = {"ig", "fb", "tiktok"}


def now():
    return dt.datetime.now(TPE)


def parse_time(s):
    return dt.datetime.strptime(s.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=TPE)


def queued():
    for jp in sorted(glob.glob(os.path.join(ROOT, "*", "job.json"))):
        d = os.path.dirname(jp)
        yield os.path.basename(d), d, json.load(open(jp, encoding="utf-8"))


def read(d, name):
    return open(os.path.join(d, name), encoding="utf-8").read()


_slim = _tracked = None


def slim():
    """Is this the robot's checkout, without the films and pictures?"""
    global _slim
    if _slim is None:
        r = subprocess.run(["git", "config", "--get", "core.sparseCheckout"], cwd=ROOT, capture_output=True, text=True)
        _slim = r.stdout.strip() == "true"
    return _slim


def there(path):
    """The file exists: on the disk, or (slim checkout) in the repository."""
    global _tracked
    if os.path.exists(path):
        return True
    if not slim():
        return False
    if _tracked is None:
        r = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True)
        _tracked = set(r.stdout.split("\0"))
    return os.path.relpath(path, ROOT) in _tracked


def bring(slug, waits=(0, 10, 40)):
    """Slim checkout: fetch the films and pictures of this one item. If GitHub does not answer we go on without them:
    every platform gets the address of the file anyway, and YouTube downloads it (youtube_publish.read_video)."""
    if not slim():
        return True
    for w in waits:
        time.sleep(w)
        # "/slug/*" and not "/slug/": only a pattern for the files themselves wins over "!*.mp4"
        r = subprocess.run(["git", "-c", "core.sparseCheckoutCone=false", "sparse-checkout", "add", f"/{slug}/*"], cwd=ROOT,
                           capture_output=True, text=True)
        if r.returncode == 0:
            return True
    print(f"{slug}: 影片或圖片沒有先抓下來，改用網址發（{r.stderr.strip()[-300:]}）", flush=True)
    return False


def problems(slug, d, job):
    """Brand rules Alex set. Any problem -> the item is not posted."""
    p = []
    try:
        parse_time(job.get("publish_at", ""))
    except ValueError:
        p.append("publish_at 格式要是 'YYYY-MM-DD HH:MM'（台北時間）")
    if job.get("kind") == "story":
        imgs = job.get("images", [])
        if not 1 <= len(imgs) <= 5:
            p.append(f"限時動態一次 1–5 張，現在 {len(imgs)} 張")
        for i in imgs:
            if not i.lower().endswith((".jpg", ".jpeg")) or not there(os.path.join(d, i)):
                p.append(f"缺圖或不是 JPEG：{i}")
        if job.get("platforms", ["ig"]) != ["ig"]:
            p.append("限時動態只發 IG")
        return p
    if job.get("kind") == "carousel":
        imgs = job.get("images", [])
        if not 2 <= len(imgs) <= 10:
            p.append(f"圖文要 2–10 張，現在 {len(imgs)} 張")
        for i in imgs:
            if not i.lower().endswith((".jpg", ".jpeg")) or not there(os.path.join(d, i)):
                p.append(f"缺圖或不是 JPEG：{i}")
        plats = job.get("platforms", ["ig"])
        if not plats or not set(plats) <= CAROUSEL_PLATFORMS:
            p.append(f"圖文的 platforms 只能是 {sorted(CAROUSEL_PLATFORMS)}")
        if "ai_images" not in job:
            p.append("job.json 要寫 ai_images: true/false")
        alts = job.get("alt_texts")
        if alts is not None:
            if not isinstance(alts, list) or len(alts) != len(imgs):
                p.append(f"alt_texts（替代文字）要跟圖片一樣多：圖 {len(imgs)} 張，替代文字 {len(alts) if isinstance(alts, list) else 0} 句")
            else:
                for n, a in enumerate(alts, 1):
                    if not str(a).strip() or len(str(a)) > 1000:
                        p.append(f"第 {n} 張的替代文字是空的或超過 1000 字")
                    for bad in ("母語人士", "保證"):
                        if bad in str(a):
                            p.append(f"第 {n} 張的替代文字出現禁用字「{bad}」")
        names = {"ig": "IG", "fb": "FB", "tiktok": "TikTok"}
        for plat in plats:
            fn = job.get(f"{plat}_caption_file", f"{plat}_caption.txt")
            cap = read(d, fn) if os.path.exists(os.path.join(d, fn)) else ""
            if not cap.strip():
                p.append(f"缺 {names.get(plat, plat)} 說明文字（{fn}）")
            if job.get("ai_images") and "圖片為 AI 生成" not in cap:
                p.append(f"AI 畫的圖，{names.get(plat, plat)} 說明欄要有「圖片為 AI 生成」")
            for bad in ("母語人士", "保證"):
                if bad in cap:
                    p.append(f"{names.get(plat, plat)} 說明欄出現禁用字「{bad}」")
        if "tiktok" in plats:
            tf = job.get("tiktok_title_file", "tiktok_title.txt")
            title = read(d, tf).strip() if os.path.exists(os.path.join(d, tf)) else ""
            if not title or len(title) > 90:
                p.append("TikTok 相片貼文要有標題（tiktok_title.txt，最多 90 字）")
        return p
    plats = set(job.get("platforms", []))
    if not plats or not plats <= VIDEO_PLATFORMS:
        p.append(f"platforms 只能是 {sorted(VIDEO_PLATFORMS)}（影片不發 Threads）")
    for k in [k for k in job if k.endswith("_file")]:
        f = os.path.join(d, job[k])
        if not os.path.exists(f) or not os.path.getsize(f):
            p.append(f"缺檔或空檔：{job[k]}")
    for k in ("video_url", "cover_url"):
        if not job.get(k, "").startswith(RAW + slug + "/"):
            p.append(f"{k} 要指向本倉庫的 {slug}/")
        elif not there(os.path.join(ROOT, job[k][len(RAW):])):
            p.append(f"倉庫裡找不到 {job[k][len(RAW):]}")
    if "ai_generated" not in job:
        p.append("job.json 要寫 ai_generated: true/false")
    elif job["ai_generated"]:
        if "ig" in plats:
            # Alex 12/24：「3 秒聽懂挑戰」系列（series = pov-listening）也發 IG，先試一週。
            # AI 短劇仍然不發 IG（Alex 12/11 決定）。
            if job.get("series") not in IG_AI_SERIES:
                p.append("AI 短劇不發 IG（Alex 12/11 決定）；只有「3 秒聽懂挑戰」系列可以")
            elif "AI 生成" not in read(d, job["ig_caption_file"]):
                p.append("AI 產生的影片，IG 文案要有「AI 生成」標示")
        if "fb" in plats and "AI 生成" not in read(d, job["fb_caption_file"]):
            p.append("AI 短劇的 FB 文案要有「AI 生成」標示")
    return p


def run_py(args, timeout=1500):
    r = subprocess.run([sys.executable] + args, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def first_json(text, key):
    for line in text.splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict) and j.get(key):
            return j
    return {}


def tiktok_link(stdout):
    pid = first_json(stdout, "publish_id").get("publish_id")
    if not pid:
        return None
    for _ in range(12):  # TikTok needs a minute or two to finish processing
        time.sleep(15)
        code, out, _ = run_py([os.path.join(TOOLS, "tiktok_publish.py"), "status", "--publish-id", pid], 120)
        ids = first_json(out, "post_ids").get("post_ids") if code == 0 else None
        if ids:
            return f"https://www.tiktok.com/@eop_english/video/{ids[0]}"
    return "publish_id " + pid + "（TikTok 還在處理，連結稍後才有）"


def post_video(slug, d, job):
    jp = os.path.join(d, "job.json")
    code, out, err = run_py([os.path.join(TOOLS, "publish_all.py"), "--job", jp])
    res = json.load(open(jp + ".result.json")) if os.path.exists(jp + ".result.json") else {}
    links, failed = {}, []
    for plat in job["platforms"]:
        r = res.get(plat, {})
        if not r.get("ok"):
            failed.append(f"{plat}: {(r.get('stdout', '') + ' ' + r.get('stderr', '')).strip()[-600:] or err[-600:]}")
            continue
        if plat in ("ig", "fb"):
            links[plat] = first_json(r["stdout"], "permalink").get("permalink")
        elif plat == "youtube":
            links["yt"] = first_json(r["stdout"], "url").get("url")
        else:
            links["tiktok"] = tiktok_link(r["stdout"])
    return links, failed, res


def tiktok_photo_link(stdout):
    link = tiktok_link(stdout)
    return link.replace("/video/", "/photo/") if link and link.startswith("https://") else link


def post_carousel(slug, d, job):
    """IG carousel + (optional) FB multi-photo post + TikTok photo post from the same slides.
    Like videos: the result of every platform is saved in job.json.result.json right away, and a platform
    already marked ok there is skipped, so retrying after a failure never posts anything twice."""
    sys.path.insert(0, TOOLS)
    import meta_publish as m
    rp = os.path.join(d, "job.json.result.json")
    res = json.load(open(rp)) if os.path.exists(rp) else {}
    urls = [RAW + f"{slug}/{i}" for i in job["images"]]
    cap = lambda plat: read(d, job.get(f"{plat}_caption_file", f"{plat}_caption.txt")).strip()
    links, failed = {}, []

    def ig():
        # alt_texts (optional, one per image): read by IG search / Google and by screen readers.
        # Making a container posts nothing, so if IG refuses the alt text we make it again without it.
        alts = [str(a).strip() for a in job.get("alt_texts") or []]
        kids = []
        for i, u in enumerate(urls):
            base = {"image_url": u, "is_carousel_item": "true"}
            alt = alts[i] if i < len(alts) else ""
            try:
                kids.append(m.call("POST", f"{m.G}/{m.IG_ID}/media", dict(base, alt_text=alt) if alt else base)["id"])
            except RuntimeError as e:
                if not alt:
                    raise
                print(f"{slug}: IG 不收第 {i + 1} 張的替代文字，改成不帶替代文字（{str(e)[:200]}）")
                kids.append(m.call("POST", f"{m.G}/{m.IG_ID}/media", base)["id"])
        c = m.call("POST", f"{m.G}/{m.IG_ID}/media", {"media_type": "CAROUSEL", "children": ",".join(kids), "caption": cap("ig")})["id"]
        m.wait_container(c, "IG carousel", timeout=300)
        mid = m.call("POST", f"{m.G}/{m.IG_ID}/media_publish", {"creation_id": c})["id"]
        return {"id": mid, "link": m.call("GET", f"{m.G}/{mid}", {"fields": "permalink"}).get("permalink")}

    def fb():
        r = m.post_fb_photos(urls, cap("fb"))
        return {"id": r["id"], "link": r["permalink"]}

    def tiktok():
        args = [os.path.join(TOOLS, "tiktok_publish.py"), "publish-photo", "--caption-file",
                os.path.join(d, job.get("tiktok_caption_file", "tiktok_caption.txt")),
                "--title-file", os.path.join(d, job.get("tiktok_title_file", "tiktok_title.txt"))]
        for u in urls:
            args += ["--image-url", u]
        if job.get("ai_images"):
            args.append("--ai-generated")
        code, out, err = run_py(args, 300)
        if code != 0:
            raise RuntimeError((out + " " + err).strip()[-600:])
        return {"id": first_json(out, "publish_id").get("publish_id"), "link": tiktok_photo_link(out)}

    for plat in job.get("platforms", ["ig"]):
        if not res.get(plat, {}).get("ok"):
            try:
                res[plat] = dict({"ig": ig, "fb": fb, "tiktok": tiktok}[plat](), ok=True)
            except Exception as e:
                res[plat] = {"ok": False, "error": str(e)[:800]}
            json.dump(res, open(rp, "w"), ensure_ascii=False, indent=1)  # save after every platform
        if res[plat].get("ok"):
            links[plat] = res[plat].get("link")
        else:
            failed.append(f"{plat}: {res[plat].get('error')}")
    return links, failed, res


def post_story(slug, d, job):
    """IG stories, one per image, in order. Each published image is saved in job.json.result.json right away
    and skipped on a retry, so nothing is posted twice."""
    sys.path.insert(0, TOOLS)
    import meta_publish as m
    rp = os.path.join(d, "job.json.result.json")
    res = json.load(open(rp)) if os.path.exists(rp) else {}
    links, failed = {}, []
    for n, img in enumerate(job["images"], 1):
        if not res.get(img, {}).get("ok"):
            try:
                c = m.call("POST", f"{m.G}/{m.IG_ID}/media", {"image_url": RAW + f"{slug}/{img}", "media_type": "STORIES"})["id"]
                m.wait_container(c, "IG story", timeout=300)
                mid = m.call("POST", f"{m.G}/{m.IG_ID}/media_publish", {"creation_id": c})["id"]
                res[img] = {"ok": True, "id": mid, "link": m.call("GET", f"{m.G}/{mid}", {"fields": "permalink"}).get("permalink")}
            except Exception as e:
                res[img] = {"ok": False, "error": str(e)[:800]}
            json.dump(res, open(rp, "w"), ensure_ascii=False, indent=1)
        if res[img].get("ok"):
            links[f"ig_story_{n}"] = res[img].get("link") or res[img].get("id")
        else:
            failed.append(f"第 {n} 則限時動態：{res[img].get('error')}")
            break  # keep the order: never post the answer without the question
    return links, failed, res


def open_issue(title, body):
    tok, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not (tok and repo):
        print("ISSUE (not opened, no token):", title, body, file=sys.stderr)
        return
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues", method="POST",
                                 data=json.dumps({"title": title, "body": body, "labels": ["發佈失敗"]}).encode(),
                                 headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"})
    try:
        urllib.request.urlopen(req, timeout=30)
    except Exception as e:
        print("could not open issue:", e, file=sys.stderr)


def fail(slug, d, job, reasons, partial=None):
    rec = {"slug": slug, "publish_at": job.get("publish_at"), "failed_at": now().isoformat(timespec="minutes"),
           "reasons": reasons, "posted_so_far": partial or {}}
    json.dump(rec, open(os.path.join(d, "FAILED.json"), "w"), ensure_ascii=False, indent=1)
    done = {k: v for k, v in (partial or {}).items() if v}
    body = (f"**{slug}**（原定 {job.get('publish_at')} 台北）沒有全部發成功，機器人已停下來、不會自己重發。\n\n"
            + ("已經發出的平台：\n" + "\n".join(f"- {k}：{v}" for k, v in done.items()) + "\n\n" if done else "")
            + "原因：\n" + "\n".join(f"- {r}" for r in reasons)
            + "\n\n處理方式：請 Claude 看這個 issue。修好後刪掉 `" + slug + "/FAILED.json` 就會在下一輪（10 分鐘內）"
              "只補發還沒成功的平台（已成功的會跳過，不會重複）。太晚而停下的，要補發就在 job.json 加 `\"allow_late\": true`"
              "，或改 publish_at。")
    open_issue(f"發佈失敗：{slug}", body)


def cmd_run():
    t, any_fail = now(), False
    for slug, d, job in queued():
        if os.path.exists(os.path.join(d, "FAILED.json")):
            continue
        try:
            when = parse_time(job.get("publish_at", ""))
        except ValueError:
            when = None
        if when and when > t:
            continue
        p = problems(slug, d, job)
        if not p and t - when > dt.timedelta(hours=LATE_LIMIT_H) and not job.get("allow_late"):
            p = [f"已經比原定時間晚了 {LATE_LIMIT_H} 小時以上（可能 GitHub 當時沒跑），要不要補發請 Alex 決定"]
        if p:
            fail(slug, d, job, p); any_fail = True; continue
        print(f"posting {slug} ({job.get('kind', 'video')}, due {job['publish_at']})", flush=True)
        bring(slug)
        try:
            links, failed, res = {"carousel": post_carousel, "story": post_story}.get(job.get("kind"), post_video)(slug, d, job)
        except Exception as e:
            links, failed, res = {}, [str(e)[:800]], {}
        if failed:
            fail(slug, d, job, failed, links); any_fail = True; continue
        os.makedirs(os.path.join(ROOT, "posted"), exist_ok=True)
        json.dump({"slug": slug, "kind": job.get("kind", "video"), "publish_at": job["publish_at"],
                   "posted_at": now().isoformat(timespec="minutes"), "links": links, "results": res},
                  open(os.path.join(ROOT, "posted", slug + ".json"), "w"), ensure_ascii=False, indent=1)
        subprocess.run(["git", "rm", "-rq", "--sparse", "--", slug], cwd=ROOT, check=False)
        subprocess.run(["rm", "-rf", "--", d], check=False)
        print(json.dumps({"posted": slug, "links": links}, ensure_ascii=False), flush=True)
    return 1 if any_fail else 0


def cmd_due():
    """exit 0 if at least one queued item (not FAILED) has reached its time or has a broken time."""
    t = now()
    for slug, d, job in queued():
        if os.path.exists(os.path.join(d, "FAILED.json")):
            continue
        try:
            if parse_time(job.get("publish_at", "")) <= t:
                return 0
        except ValueError:
            return 0
    return 1


def cmd_validate():
    bad = 0
    for slug, d, job in queued():
        p = problems(slug, d, job)
        state = "FAILED（等人處理）" if os.path.exists(os.path.join(d, "FAILED.json")) else ("有問題" if p else "OK")
        print(f"{job.get('publish_at', '?')}  {slug}  {state}" + "".join(f"\n   - {x}" for x in p))
        bad += bool(p)
    return 1 if bad else 0


def cmd_check():
    out = {"queue_ok": cmd_validate() == 0}
    for name, args in (("meta", ["meta_publish.py", "--video-url", "x", "--dry-run"]),
                       ("youtube", ["youtube_publish.py", "--dry-run"]),
                       ("tiktok", ["tiktok_publish.py", "dry-run"])):
        code, so, se = run_py([os.path.join(TOOLS, args[0])] + args[1:], 180)
        out[name] = {"ok": code == 0, "out": (so + " " + se).strip()[-400:]}
    out["checked_at"] = now().isoformat(timespec="minutes")
    os.makedirs(os.path.join(ROOT, "status"), exist_ok=True)
    json.dump(out, open(os.path.join(ROOT, "status", "last_check.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if all(v["ok"] for k, v in out.items() if isinstance(v, dict)) else 1


if __name__ == "__main__":
    sys.exit({"run": cmd_run, "due": cmd_due, "validate": cmd_validate, "check": cmd_check}[sys.argv[1]]())
