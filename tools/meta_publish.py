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
import argparse, json, os, sys, time, urllib.parse, urllib.request

V = "v26.0"
PAGE_ID = "536983366160288"          # EOP 線上英文家教
IG_ID = "17841471492406521"          # eop_english
G = f"https://graph.facebook.com/{V}"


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


def post_fb(a):
    # rupload.facebook.com cannot be used here: the proxy forces the system-user
    # token onto it ("Supplied user is not the owner of this video"). Posting the
    # vertical video to /{page}/videos with file_url publishes it as a Reel.
    pt = page_token()
    params = {"file_url": a.video_url, "access_token": pt,
              "description": open(a.fb_caption_file, encoding="utf-8").read()}
    if a.fb_title:
        params["title"] = a.fb_title
    ai_label = None
    if a.ai_generated:
        # Not documented for Page videos (only IG media and Page video_stories),
        # so try it and fall back to posting without it if Meta rejects the field.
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
            return {"platform": "facebook", "id": vid, "ai_label": ai_label,
                    "permalink": "https://www.facebook.com" + st.get("permalink_url", f"/reel/{vid}/")}
        if st.get("status", {}).get("video_status") == "error":
            raise RuntimeError(f"FB video error: {st.get('status')}")
        time.sleep(10)
    raise RuntimeError(f"FB video {vid} not published after 600s")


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
