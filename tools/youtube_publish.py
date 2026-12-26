#!/usr/bin/env python3
"""Upload a video to the EOP YouTube channel with the official YouTube Data API.

Auth: env vars YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN (scope youtube.upload).
Until the Google project passes the API audit, uploads are forced to private by YouTube.

  python3 tools/youtube_publish.py --video-url URL --title "..." --description-file yt.txt \
      [--tags a,b,c] [--privacy private|unlisted|public] [--ai-generated] [--dry-run]
"""
import argparse, json, os, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = "https://raw.githubusercontent.com/gnsam62510-hash/eop-publish-videos/main/"
TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
RETRY_WAITS = (5, 15, 45, 90)  # seconds between download attempts


class HttpError(RuntimeError):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def http(method, url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise HttpError(e.code, f"HTTP {e.code} {method} {url.split('?')[0]}: {body[:500]}") from None


def read_video(url):
    """The bytes of the video. A queued video lies in this repo's own checkout, so it is read from disk: on
    2026-12-26 GitHub's file host answered 503 to the robot at 12:00, 18:02 and 22:57 and no Short went out.
    Anything else is downloaded, with a few more tries while the server is busy or unreachable."""
    if url.startswith(RAW):
        local = os.path.join(ROOT, urllib.parse.unquote(url[len(RAW):]))
        if os.path.isfile(local):
            with open(local, "rb") as f:
                return f.read()
    for wait in RETRY_WAITS + (None,):
        try:
            return http("GET", url)[2]
        except (HttpError, urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if wait is None or (isinstance(e, HttpError) and e.code != 429 and e.code < 500):
                raise
            time.sleep(wait)


def access_token():
    missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN") if not os.environ.get(k)]
    if missing:
        raise RuntimeError("missing env vars: " + ", ".join(missing))
    body = urllib.parse.urlencode({
        "client_id": os.environ["YT_CLIENT_ID"].strip(),
        "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
        "refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(),
        "grant_type": "refresh_token"}).encode()
    _, _, raw = http("POST", TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded"})
    j = json.loads(raw)
    return j["access_token"], j.get("scope", ""), j.get("expires_in")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video-url")
    p.add_argument("--title")
    p.add_argument("--description-file")
    p.add_argument("--tags", default="")
    p.add_argument("--privacy", default="public", choices=["private", "unlisted", "public"])
    p.add_argument("--ai-generated", action="store_true", help="declare altered/synthetic content (use for AI drama)")
    p.add_argument("--dry-run", action="store_true", help="only check that the refresh token still works")
    a = p.parse_args()

    tok, scope, exp = access_token()
    if a.dry_run:
        print(json.dumps({"ok": True, "scope": scope, "access_token_expires_in": exp}))
        return
    if not (a.video_url and a.title):
        sys.exit("--video-url and --title are required")

    desc = open(a.description_file, encoding="utf-8").read() if a.description_file else ""
    status = {"privacyStatus": a.privacy, "selfDeclaredMadeForKids": False}
    if a.ai_generated:
        status["containsSyntheticMedia"] = True
    meta = {"snippet": {"title": a.title[:100], "description": desc, "categoryId": "27",
                        "tags": [t.strip() for t in a.tags.split(",") if t.strip()],
                        "defaultLanguage": "zh-TW"},
            "status": status}

    video = read_video(a.video_url)
    auth = {"Authorization": f"Bearer {tok}"}
    _, h, _ = http("POST", UPLOAD_URL + "?uploadType=resumable&part=snippet,status",
                   json.dumps(meta).encode(),
                   {**auth, "Content-Type": "application/json; charset=UTF-8",
                    "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(video))})
    session = h.get("Location") or h.get("location")
    _, _, raw = http("PUT", session, video, {**auth, "Content-Type": "video/mp4"})
    j = json.loads(raw)
    print(json.dumps({"platform": "youtube", "id": j["id"], "url": f"https://www.youtube.com/shorts/{j['id']}",
                      "privacy": j.get("status", {}).get("privacyStatus"),
                      "upload_status": j.get("status", {}).get("uploadStatus")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
