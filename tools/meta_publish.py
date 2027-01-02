#!/usr/bin/env python3
"""Post one finished EOP reel to Instagram (Trial Reel by default) and the Facebook Page
through Meta's official Graph API.

Auth: the token is NOT stored here. In the Claude cloud environment the network secret adds
"Authorization: Bearer <system-user token>" to requests for graph.facebook.com.
On GitHub Actions (no proxy) set META_TOKEN to a never-expiring token: either the system-user
token (EOP Publisher) or the Page token. It is sent as the access_token parameter.

Usage:
  python3 tools/meta_publish.py --video-url URL --cover-url URL \
      --ig-caption-file ig.txt [--first-comment "..."] \
      --fb-caption-file fb.txt [--fb-title "..."] [--ig-normal] [--ai-generated] [--only ig|fb] [--dry-run]
Prints one JSON line per platform: {"platform":..,"id":..,"permalink":..} or {"error":..}.
"""
import argparse, json, mimetypes, os, sys, time, urllib.parse, urllib.request, uuid

V = "v26.0"
PAGE_ID = "536983366160288"          # EOP 線上英文家教
IG_ID = "17841471492406521"          # eop_english
G = f"https://graph.facebook.com/{V}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = "https://raw.githubusercontent.com/gnsam62510-hash/eop-publish-videos/main/"


def env_token():
    return (os.environ.get("META_TOKEN") or os.environ.get("META_PAGE_TOKEN") or "").strip()


def call(method, url, params=None, headers=None, data=None):
    h = dict(headers or {})
    tok = env_token()
    if tok and "access_token" not in (params or {}):
        params = dict(params or {}, access_token=tok)
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, method=method, headers=h, data=data)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        raise RuntimeError(f"HTTP {e.code} {method} {url.split('?')[0]}: {body[:500]}") from None


def local_file(url):
    """Queued pictures and videos lie in this repo's own checkout: the path of the file behind `url`, or None.
    Facebook normally fetches a file from its public GitHub address. On 2026-12-28 it could not (code 324,
    "Missing or invalid image file", at 11:04, 11:44 and 11:49, while the same 7 pictures were fine), so when
    that fails we hand over the file itself."""
    if url.startswith(RAW):
        path = os.path.join(ROOT, urllib.parse.unquote(url[len(RAW):]))
        if os.path.isfile(path):
            return path
    return None


def warn(platform, text, error):
    print(json.dumps({"platform": platform, "warning": text, "error": str(error)[:300]}, ensure_ascii=False),
          file=sys.stderr, flush=True)


def wait_container(cid, label, timeout=600):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = call("GET", f"{G}/{cid}", {"fields": "status_code,status"})
        code = st.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"{label} container {code}: {st.get('status')}")
        time.sleep(10)
    raise RuntimeError(f"{label} container not ready after {timeout}s")


def post_ig(a):
    params = {"media_type": "REELS", "video_url": a.video_url,
              "caption": open(a.ig_caption_file, encoding="utf-8").read(),
              "share_to_feed": "true"}
    if a.cover_url:
        params["cover_url"] = a.cover_url
    if not a.ig_normal:
        # SS_PERFORMANCE = Instagram auto-shares the trial to followers if it does well in 72 h.
        # MANUAL never reaches followers unless someone taps "share to everyone" in the app.
        params["trial_params"] = json.dumps({"graduation_strategy": a.ig_graduation})
    if a.ai_generated:
        params["is_ai_generated"] = "true"
    c = call("POST", f"{G}/{IG_ID}/media", params)
    wait_container(c["id"], "IG")
    m = call("POST", f"{G}/{IG_ID}/media_publish", {"creation_id": c["id"]})
    mid = m["id"]
    if a.first_comment:
        call("POST", f"{G}/{mid}/comments", {"message": a.first_comment})
    link = call("GET", f"{G}/{mid}", {"fields": "permalink"}).get("permalink")
    return {"platform": "instagram", "trial": not a.ig_normal, "id": mid, "permalink": link}


def page_token():
    # Facebook Page endpoints (video_reels) refuse the system-user token and need a
    # Page token. The proxy overwrites any Authorization header, so the Page token
    # must travel as the access_token query parameter.
    if env_token():
        try:
            for pg in call("GET", f"{G}/me/accounts", {"fields": "id,access_token"}).get("data", []):
                if pg["id"] == PAGE_ID:
                    return pg["access_token"]
        except RuntimeError:
            pass
        return env_token()  # META_TOKEN is already the Page token (/me is the Page itself)
    for pg in call("GET", f"{G}/me/accounts", {"fields": "id,access_token"}).get("data", []):
        if pg["id"] == PAGE_ID:
            return pg["access_token"]
    raise RuntimeError("system user cannot see the Page token")


def rupload(vid, pt, headers, data=None):
    req = urllib.request.Request(f"https://rupload.facebook.com/video-upload/{V}/{vid}", method="POST", data=data,
                                 headers=dict({"Authorization": f"OAuth {pt}"}, **headers))
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            up = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"rupload HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None
    if not up.get("success"):
        raise RuntimeError(f"rupload failed: {up}")


def fb_reels_upload(a, pt, extra):
    """Meta's official Reels publishing flow (start -> hosted-file upload -> finish).
    Posts made by our app through the plain /{page}/videos endpoint (12/5-12/15) all stayed
    at 0-50 plays while the same Page's Reels posted by hand or by Metricool got 150-1,100,
    so Reels go through this flow. rupload needs the Page token in the Authorization
    header: works on GitHub Actions, but not behind the Claude proxy (see post_fb fallback)."""
    vid = call("POST", f"{G}/{PAGE_ID}/video_reels",
               {"upload_phase": "start", "access_token": pt})["video_id"]
    try:
        rupload(vid, pt, {"file_url": a.video_url})
    except Exception as e:
        path = local_file(a.video_url)
        if not path:
            raise
        warn("facebook", "Facebook could not fetch the video, sending the file itself", e)
        with open(path, "rb") as f:
            data = f.read()
        rupload(vid, pt, {"offset": "0", "file_size": str(len(data))}, data)
    params = {"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
              "description": open(a.fb_caption_file, encoding="utf-8").read(), "access_token": pt}
    params.update(extra)
    r = call("POST", f"{G}/{PAGE_ID}/video_reels", params)
    if not r.get("success", True):
        raise RuntimeError(f"reels finish failed: {r}")
    return vid


def post_fb(a):
    pt = page_token()
    ai_label = None
    method = "reels"
    vid = None
    if os.environ.get("FB_METHOD", "reels") == "reels":
        try:
            if a.ai_generated:
                try:
                    vid = fb_reels_upload(a, pt, {"is_ai_generated": "true"})
                    ai_label = "sent"
                except RuntimeError as e:
                    if "is_ai_generated" not in str(e) and "(#100)" not in str(e):
                        raise
                    ai_label = "rejected: " + str(e)[:200]
                    vid = fb_reels_upload(a, pt, {})
            else:
                vid = fb_reels_upload(a, pt, {})
        except Exception as e:
            print(json.dumps({"platform": "facebook", "warning": "reels flow failed, using /videos",
                              "error": str(e)[:300]}, ensure_ascii=False), file=sys.stderr, flush=True)
            vid = None
    if vid is None:
        # Old way (kept as fallback): a vertical video posted to /{page}/videos with
        # file_url also shows up as a Reel, but got almost no reach (see fb_reels_upload).
        method = "videos"
        params = {"file_url": a.video_url, "access_token": pt,
                  "description": open(a.fb_caption_file, encoding="utf-8").read()}
        if a.fb_title:
            params["title"] = a.fb_title
        if a.ai_generated:
            try:
                vid = call("POST", f"{G}/{PAGE_ID}/videos", dict(params, is_ai_generated="true"))["id"]
                ai_label = "sent"
            except RuntimeError as e:
                if "is_ai_generated" not in str(e) and "(#100)" not in str(e):
                    raise
                ai_label = "rejected: " + str(e)[:200]
                vid = call("POST", f"{G}/{PAGE_ID}/videos", params)["id"]
        else:
            vid = call("POST", f"{G}/{PAGE_ID}/videos", params)["id"]
    t0 = time.time()
    while time.time() - t0 < 600:
        try:
            st = call("GET", f"{G}/{vid}", {"fields": "status,permalink_url", "access_token": pt})
        except Exception:
            # Right after the POST the new video can briefly read as "does not exist"
            # (seen 2026-12-09): it was published anyway, so keep polling.
            time.sleep(10)
            continue
        ph = st.get("status", {}).get("publishing_phase", {})
        if ph.get("publish_status") == "published":
            return {"platform": "facebook", "id": vid, "ai_label": ai_label, "method": method,
                    "permalink": "https://www.facebook.com" + st.get("permalink_url", f"/reel/{vid}/")}
        if st.get("status", {}).get("video_status") == "error":
            raise RuntimeError(f"FB video error: {st.get('status')}")
        time.sleep(10)
    raise RuntimeError(f"FB video {vid} not published after 600s")


def fb_photo(url, pt):
    """Upload one photo without publishing it and return its id."""
    params = {"published": "false", "access_token": pt}
    try:
        return call("POST", f"{G}/{PAGE_ID}/photos", dict(params, url=url))["id"]
    except RuntimeError as e:
        path = local_file(url)
        if not path:
            raise
        warn("facebook", "Facebook could not fetch the picture, sending the file itself", e)
    with open(path, "rb") as f:
        data = f.read()
    mark = uuid.uuid4().hex
    kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="source"; filename="{os.path.basename(path)}"\r\n'
            f"Content-Type: {kind}\r\n\r\n").encode() + data + f"\r\n--{mark}--\r\n".encode()
    return call("POST", f"{G}/{PAGE_ID}/photos", params,
                headers={"Content-Type": f"multipart/form-data; boundary={mark}"}, data=body)["id"]


def post_fb_photos(image_urls, caption):
    """One Facebook Page post with several photos (used for the IG carousels, 2026-12-23).
    Each photo is first uploaded unpublished, then one feed post attaches them all."""
    pt = page_token()
    ids = [fb_photo(u, pt) for u in image_urls]
    r = call("POST", f"{G}/{PAGE_ID}/feed",
             {"message": caption, "attached_media": json.dumps([{"media_fbid": i} for i in ids]), "access_token": pt})
    link = None
    try:
        link = call("GET", f"{G}/{r['id']}", {"fields": "permalink_url", "access_token": pt}).get("permalink_url")
    except RuntimeError:
        pass
    return {"platform": "facebook", "id": r["id"], "permalink": link or f"https://www.facebook.com/{r['id']}"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video-url", required=True)
    p.add_argument("--cover-url")
    p.add_argument("--ig-caption-file")
    p.add_argument("--first-comment")
    p.add_argument("--fb-caption-file")
    p.add_argument("--fb-title")
    p.add_argument("--ig-normal", action="store_true", help="normal Reel instead of Trial Reel")
    p.add_argument("--ig-graduation", choices=["SS_PERFORMANCE", "MANUAL"], default="SS_PERFORMANCE",
                   help="trial reel graduation: SS_PERFORMANCE (auto, default) or MANUAL")
    p.add_argument("--ai-generated", action="store_true", help="declare AI-made content on IG (use for AI drama)")
    p.add_argument("--only", choices=["ig", "fb"])
    p.add_argument("--dry-run", action="store_true", help="only check the token can see the Page and IG")
    a = p.parse_args()
    if a.dry_run:
        print(json.dumps(call("GET", f"{G}/{PAGE_ID}",
              {"fields": "name,instagram_business_account{username}"}), ensure_ascii=False))
        r = call("GET", f"{G}/{PAGE_ID}/video_reels", {"limit": 1, "fields": "id",
                                                        "access_token": page_token()})
        print(json.dumps({"page_token_ok": "data" in r}))
        return
    failed = False
    for name, fn in (("ig", post_ig), ("fb", post_fb)):
        if a.only and a.only != name:
            continue
        try:
            print(json.dumps(fn(a), ensure_ascii=False), flush=True)
        except Exception as e:
            print(json.dumps({"platform": name, "error": str(e)}, ensure_ascii=False), flush=True)
            failed = True
    if failed:
        sys.exit(1)  # so publish_all.py records the platform as failed instead of ok


if __name__ == "__main__":
    main()
