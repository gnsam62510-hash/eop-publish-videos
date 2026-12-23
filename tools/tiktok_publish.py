#!/usr/bin/env python3
"""Publish a video to our own TikTok account via TikTok API for Business (Accounts API).

Env: TIKTOK_APP_ID, TIKTOK_APP_SECRET  (set by the owner in the environment settings)
Token store: TIKTOK_TOKEN_FILE (default /mnt/project-files/發佈/.tiktok_token.json), written by
`exchange`, refreshed automatically. This script never prints secrets or tokens.

Commands:
  auth-url                       print the authorization URL for the account holder
  exchange --redirect-url URL    exchange the auth_code in the redirected URL (valid 10 min, once)
  dry-run                        refresh the token and show granted scopes (posts nothing)
  property-add --url U [--domain]   add a URL prefix (default) or domain; prints file_name/signature
  property-verify --url U [--domain]
  property-list
  publish --video-url U --caption-file F [--cover-url U] [--ai-generated] [--draft]
  publish-photo --image-url U [--image-url U ...] --caption-file F [--title-file F] [--ai-generated]
                [--privacy PUBLIC_TO_EVERYONE|SELF_ONLY]     photo post (2-35 JPEG/WebP; SELF_ONLY = only the account sees it)
  status --publish-id ID
"""
import argparse, json, os, sys, time, urllib.parse, urllib.request

API = "https://business-api.tiktok.com/open_api/v1.3"
REDIRECT = os.environ.get("TIKTOK_REDIRECT_URI", "https://eopenglish.com/")
TOKEN_FILE = os.environ.get("TIKTOK_TOKEN_FILE", "/mnt/project-files/發佈/.tiktok_token.json")
SCOPES = "user.info.basic,user.info.username,user.info.stats,user.info.profile,user.account.type,user.insights,video.list,video.insights,comment.list,comment.list.manage,video.publish,video.upload,biz.spark.auth,discovery.search.words"


def env(name):
    v = os.environ.get(name, "").strip()
    if not v:
        sys.exit(f"missing environment variable {name}")
    return v


def call(method, path, body=None, token=None, query=None):
    url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Access-Token"] = token
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code} on {path}: {e.read().decode(errors='replace')[:500]}")
    if out.get("code") != 0:
        sys.exit(f"TikTok error on {path}: code={out.get('code')} message={out.get('message')} request_id={out.get('request_id')}")
    return out.get("data") or {}


def save_token(d):
    keep = {"refresh_token": d["refresh_token"], "open_id": d["open_id"], "scope": d.get("scope", ""),
            "access_token": d["access_token"], "access_expires_at": int(time.time()) + int(d.get("expires_in", 86400)) - 300,
            "refresh_expires_at": int(time.time()) + int(d.get("refresh_token_expires_in", 31536000))}
    os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
    tmp = TOKEN_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(keep, f)
    os.replace(tmp, TOKEN_FILE)
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass
    return keep


def load_token():
    if not os.path.exists(TOKEN_FILE):
        sys.exit("no TikTok authorization stored yet: run `exchange` after the account holder authorizes")
    t = json.load(open(TOKEN_FILE))
    if t.get("access_expires_at", 0) > time.time():
        return t
    d = call("POST", "/tt_user/oauth2/refresh_token/", {"client_id": env("TIKTOK_APP_ID"), "client_secret": env("TIKTOK_APP_SECRET"),
                                                        "grant_type": "refresh_token", "refresh_token": t["refresh_token"]})
    d.setdefault("open_id", t["open_id"])
    d.setdefault("refresh_token", t["refresh_token"])
    return save_token(d)


def prop_meta(a):
    return {"url": a.url, "property_type": 1 if a.domain else 2}


def main():
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("auth-url"); s.add_parser("dry-run"); s.add_parser("property-list")
    x = s.add_parser("exchange"); x.add_argument("--redirect-url", required=True)
    for n in ("property-add", "property-verify"):
        q = s.add_parser(n); q.add_argument("--url", required=True); q.add_argument("--domain", action="store_true")
    b = s.add_parser("publish"); b.add_argument("--video-url", required=True); b.add_argument("--caption-file", required=True)
    b.add_argument("--cover-url"); b.add_argument("--ai-generated", action="store_true"); b.add_argument("--draft", action="store_true")
    ph = s.add_parser("publish-photo"); ph.add_argument("--image-url", action="append", required=True)
    ph.add_argument("--caption-file", required=True); ph.add_argument("--title-file"); ph.add_argument("--ai-generated", action="store_true")
    ph.add_argument("--privacy", default="PUBLIC_TO_EVERYONE", choices=["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"])
    ph.add_argument("--cover-index", type=int, default=0)
    st = s.add_parser("status"); st.add_argument("--publish-id", required=True)
    a = p.parse_args()

    if a.cmd == "auth-url":
        print("https://www.tiktok.com/v2/auth/authorize?" + urllib.parse.urlencode(
            {"client_key": env("TIKTOK_APP_ID"), "scope": SCOPES, "response_type": "code", "redirect_uri": REDIRECT}) + "&disable_auto_auth=1")
    elif a.cmd == "exchange":
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(a.redirect_url).query)
        code = (qs.get("auth_code") or qs.get("code") or [""])[0]
        if not code:
            sys.exit("no auth_code/code parameter in the redirected URL")
        d = call("POST", "/tt_user/oauth2/token/", {"client_id": env("TIKTOK_APP_ID"), "client_secret": env("TIKTOK_APP_SECRET"),
                                                   "grant_type": "authorization_code", "auth_code": code, "redirect_uri": REDIRECT})
        t = save_token(d)
        print(json.dumps({"ok": True, "scope": t["scope"], "refresh_valid_days": (t["refresh_expires_at"] - int(time.time())) // 86400}))
    elif a.cmd == "dry-run":
        t = load_token()
        info = call("POST", "/tt_user/token_info/get/", {"app_id": env("TIKTOK_APP_ID"), "access_token": t["access_token"]})
        print(json.dumps({"ok": True, "scope": info.get("scope", t["scope"]), "refresh_valid_days": (t["refresh_expires_at"] - int(time.time())) // 86400}, ensure_ascii=False))
    elif a.cmd in ("property-add", "property-verify"):
        d = call("POST", "/business/property/" + a.cmd.split("-")[1] + "/", {"app_id": env("TIKTOK_APP_ID"), "secret": env("TIKTOK_APP_SECRET"), "url_property_meta": prop_meta(a)})
        print(json.dumps(d, ensure_ascii=False))  # signature/file_name are verification values, not credentials
    elif a.cmd == "property-list":
        print(json.dumps(call("GET", "/business/property/list/", query={"app_id": env("TIKTOK_APP_ID"), "secret": env("TIKTOK_APP_SECRET")}), ensure_ascii=False))
    elif a.cmd == "publish":
        t = load_token()
        post = {"caption": open(a.caption_file, encoding="utf-8").read().strip(), "is_brand_organic": False, "is_branded_content": False,
                "disable_comment": False, "disable_duet": False, "disable_stitch": False}
        if a.ai_generated:
            post["is_ai_generated"] = True
        if a.draft:
            post["upload_to_draft"] = True  # keep caption and AI label on drafts too
        body = {"business_id": t["open_id"], "video_url": a.video_url, "post_info": post}
        if a.cover_url:
            body["custom_thumbnail_url"] = a.cover_url
        d = call("POST", "/business/video/publish/", body, token=t["access_token"])
        print(json.dumps({"ok": True, "publish_id": d.get("share_id") or d.get("publish_id"), "raw": d}, ensure_ascii=False))
    elif a.cmd == "publish-photo":
        # Photo post ("相片模式"). Field names checked against the live API on 2026-12-23: photo_images (public
        # URLs under the verified URL prefix), photo_cover_index, post_info.{title<=90,caption,privacy_level,
        # auto_add_music,is_ai_generated}. There is no draft option for photos.
        t = load_token()
        if not 1 <= len(a.image_url) <= 35:
            sys.exit("a photo post takes 1-35 images")
        post = {"caption": open(a.caption_file, encoding="utf-8").read().strip(), "privacy_level": a.privacy,
                "is_brand_organic": False, "is_branded_content": False, "disable_comment": False, "auto_add_music": True}
        if a.title_file:
            post["title"] = open(a.title_file, encoding="utf-8").read().strip()[:90]
        if a.ai_generated:
            post["is_ai_generated"] = True
        d = call("POST", "/business/photo/publish/", {"business_id": t["open_id"], "photo_images": a.image_url,
                                                     "photo_cover_index": a.cover_index, "post_info": post}, token=t["access_token"])
        print(json.dumps({"ok": True, "publish_id": d.get("share_id") or d.get("publish_id"), "raw": d}, ensure_ascii=False))
    elif a.cmd == "status":
        t = load_token()
        print(json.dumps(call("GET", "/business/publish/status/", token=t["access_token"], query={"business_id": t["open_id"], "publish_id": a.publish_id}), ensure_ascii=False))


if __name__ == "__main__":
    main()
