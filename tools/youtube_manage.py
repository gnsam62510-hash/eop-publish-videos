#!/usr/bin/env python3
"""Edit titles, descriptions and playlists of videos already on the EOP YouTube channel.

Auth: env vars YT_CLIENT_ID, YT_CLIENT_SECRET and YT_MANAGE_REFRESH_TOKEN (falls back to the
token file named by YT_MANAGE_TOKEN_FILE, then to YT_REFRESH_TOKEN). The refresh token needs scope youtube.force-ssl (youtube.upload alone
cannot read or edit videos).

  python3 tools/youtube_manage.py check
  python3 tools/youtube_manage.py apply --plan plan.json --what videos|playlists|all [--dry-run]
  python3 tools/youtube_manage.py restore --backup backup.json [--dry-run]

plan.json: {"playlists": {KEY: {"title", "existing": playlistId|null}}, "playlist_description",
            "compilation": videoId, "videos": [{"id", "new_title", "new_description", "playlists": [KEY]}]}
backup.json: {videoId: {"title", "description"}}

Every step skips what is already done, so a run that stops (for example on the daily
API quota: an update or insert costs 50 of 10,000 units) can simply be started again.
A log of what was changed is appended to --log (default youtube_manage_log.jsonl).
"""
import argparse, json, os, sys, time, urllib.error, urllib.parse, urllib.request

API = "https://www.googleapis.com/youtube/v3/"
NEEDED = "https://www.googleapis.com/auth/youtube.force-ssl"


class Quota(Exception):
    pass


def token():
    rt = os.environ.get("YT_MANAGE_REFRESH_TOKEN")
    tf = os.environ.get("YT_MANAGE_TOKEN_FILE", "/mnt/project-files/發佈/.youtube_manage_token.json")
    if not rt and os.path.exists(tf):
        rt = json.load(open(tf)).get("refresh_token")
    rt = rt or os.environ.get("YT_REFRESH_TOKEN")
    missing = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET") if not os.environ.get(k)]
    if missing or not rt:
        sys.exit("missing env vars: " + ", ".join(missing + ([] if rt else ["YT_MANAGE_REFRESH_TOKEN"])))
    body = urllib.parse.urlencode({
        "client_id": os.environ["YT_CLIENT_ID"].strip(), "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
        "refresh_token": rt.strip(), "grant_type": "refresh_token"}).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        j = json.loads(urllib.request.urlopen(req, timeout=60).read())
    except urllib.error.HTTPError as e:
        sys.exit(f"token refresh failed: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}")
    return j["access_token"], j.get("scope", "")


class YT:
    def __init__(self):
        self.tok, self.scope = token()

    def call(self, method, path, params=None, body=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + self.tok, "Content-Type": "application/json; charset=UTF-8"})
        try:
            raw = urllib.request.urlopen(req, timeout=120).read()
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if "quotaExceeded" in text or "rateLimitExceeded" in text:
                raise Quota(text[:200]) from None
            raise RuntimeError(f"HTTP {e.code} {method} {path}: {text[:500]}") from None

    def pages(self, path, params):
        params = dict(params, maxResults=50)
        while True:
            j = self.call("GET", path, params)
            yield from j.get("items", [])
            if not j.get("nextPageToken"):
                return
            params["pageToken"] = j["nextPageToken"]

    def videos(self, ids):
        out = {}
        for i in range(0, len(ids), 50):
            for it in self.call("GET", "videos", {"part": "snippet,status", "id": ",".join(ids[i:i + 50])}).get("items", []):
                out[it["id"]] = it
        return out


def log(path, **rec):
    rec["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def set_snippet(yt, cur, title, desc, dry, logf):
    """Update title/description only; every other snippet field is sent back unchanged."""
    sn = cur["snippet"]
    if sn.get("title") == title and sn.get("description", "") == desc:
        return "same"
    if dry:
        return "would-change"
    new = {"title": title, "description": desc, "categoryId": sn["categoryId"]}
    for k in ("tags", "defaultLanguage", "defaultAudioLanguage"):
        if sn.get(k):
            new[k] = sn[k]
    yt.call("PUT", "videos", {"part": "snippet"}, {"id": cur["id"], "snippet": new})
    log(logf, action="video", id=cur["id"], old_title=sn.get("title"), new_title=title,
        old_description=sn.get("description", ""))
    return "changed"


def apply_videos(yt, plan, dry, logf):
    cur = yt.videos([v["id"] for v in plan["videos"]])
    count = {}
    for v in plan["videos"]:
        if v["id"] not in cur:
            r = "not-found"
        else:
            try:
                r = set_snippet(yt, cur[v["id"]], v["new_title"], v["new_description"], dry, logf)
            except RuntimeError as e:  # e.g. a title locked by a running Test & Compare
                r = "failed"
                print("failed", v["id"], str(e)[:300].replace("\n", " "))
        count[r] = count.get(r, 0) + 1
        if r in ("not-found",):
            print(r, v["id"])
    print("videos:", count)


def apply_playlists(yt, plan, dry, logf):
    mine = {p["id"]: p for p in yt.pages("playlists", {"part": "snippet,status", "mine": "true"})}
    by_title = {p["snippet"]["title"]: p["id"] for p in mine.values()}
    desc = plan.get("playlist_description", "")
    comp = plan.get("compilation")
    for key, spec in plan["playlists"].items():
        pid = spec.get("existing") if spec.get("existing") in mine else by_title.get(spec["title"])
        if not pid:
            if dry:
                print("would-create playlist", spec["title"])
                continue
            j = yt.call("POST", "playlists", {"part": "snippet,status"}, {
                "snippet": {"title": spec["title"], "description": desc, "defaultLanguage": "zh-TW"},
                "status": {"privacyStatus": "public"}})
            pid = j["id"]
            log(logf, action="playlist-create", id=pid, title=spec["title"])
        else:
            sn = mine[pid]["snippet"]
            if sn["title"] != spec["title"] or sn.get("description", "") != desc:
                if dry:
                    print("would-rename playlist", sn["title"], "->", spec["title"])
                else:
                    yt.call("PUT", "playlists", {"part": "snippet"},
                            {"id": pid, "snippet": {"title": spec["title"], "description": desc}})
                    log(logf, action="playlist-update", id=pid, old_title=sn["title"],
                        old_description=sn.get("description", ""), new_title=spec["title"])
        try:
            have = {it["snippet"]["resourceId"]["videoId"] for it in
                    yt.pages("playlistItems", {"part": "snippet", "playlistId": pid})}
        except RuntimeError as e:  # a playlist created seconds ago is not readable yet
            if "playlistNotFound" not in str(e):
                raise
            have = set()
        want = [v["id"] for v in plan["videos"] if key in v.get("playlists", [])]
        if comp in want:  # the long compilation leads every playlist it belongs to
            want = [comp] + [x for x in want if x != comp]
        todo = [x for x in want if x not in have]
        print(f"playlist {key} {spec['title']}: has {len(have)}, adding {len(todo)}")
        if dry:
            continue
        for vid in todo:
            for attempt in range(5):  # a new playlist answers 404/409 for a short while
                try:
                    yt.call("POST", "playlistItems", {"part": "snippet"}, {"snippet": {
                        "playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
                    break
                except RuntimeError as e:
                    if attempt == 4 or not ("HTTP 409" in str(e) or "HTTP 404" in str(e)):
                        raise
                    time.sleep(10)
            log(logf, action="playlist-add", playlist=pid, id=vid)


def restore(yt, backup, dry, logf):
    cur = yt.videos(list(backup))
    count = {}
    for vid, b in backup.items():
        r = set_snippet(yt, cur[vid], b["title"], b["description"], dry, logf) if vid in cur else "not-found"
        count[r] = count.get(r, 0) + 1
    print("restore:", count)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["check", "apply", "restore"])
    p.add_argument("--plan")
    p.add_argument("--backup")
    p.add_argument("--what", default="all", choices=["videos", "playlists", "all"])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--log", default="youtube_manage_log.jsonl")
    a = p.parse_args()
    yt = YT()
    if a.cmd == "check":
        ok = NEEDED in yt.scope.split()
        print(json.dumps({"ok": ok, "scope": yt.scope}))
        sys.exit(0 if ok else 1)
    try:
        if a.cmd == "apply":
            plan = json.load(open(a.plan, encoding="utf-8"))
            if a.what in ("videos", "all"):
                apply_videos(yt, plan, a.dry_run, a.log)
            if a.what in ("playlists", "all"):
                apply_playlists(yt, plan, a.dry_run, a.log)
        else:
            restore(yt, json.load(open(a.backup, encoding="utf-8")), a.dry_run, a.log)
    except Quota as e:
        print("STOPPED: daily API quota reached; run the same command again tomorrow.", e)
        sys.exit(2)


if __name__ == "__main__":
    main()
