#!/usr/bin/env python3
"""Daily performance collector: per-post numbers from the official IG, FB, YouTube and TikTok APIs.

Writes (repo root):
  stats/latest.csv            one row per post per platform (posts of the last DAYS days)
  stats/latest.json           same rows + per-platform status (what worked, what is missing)
  stats/history/YYYY-MM-DD.csv  daily snapshot (Taipei date), so growth over time can be compared

Commands:
  collect   pull everything and write the files (never posts anything)
  due       exit 0 if today's snapshot (Taipei) does not exist yet

Credentials (env). Nothing is printed.
  META_TOKEN            publisher token (no insights permission): IG likes/comments, FB legacy views/likes/comments.
                        Not needed inside the Claude cloud env, where the proxy injects it.
  STATS_META_TOKEN      optional system-user token that also has instagram_manage_insights + read_insights:
                        adds IG views / reach / avg watch / 3-second skip rate and FB Reels plays.
  YT_CLIENT_ID, YT_CLIENT_SECRET
  STATS_YT_REFRESH_TOKEN optional refresh token with youtube.readonly + yt-analytics.readonly:
                        adds exact YouTube views, avg view duration and % viewed for every video.
                        Without it, YouTube views/likes come from the public channel feed (newest 15 only).
  TIKTOK_APP_ID, TIKTOK_APP_SECRET, TIKTOK_TOKEN_FILE  (same as the publisher; needs video.list scope)
"""
import csv, datetime as dt, json, os, re, sys, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "stats")
TPE = dt.timezone(dt.timedelta(hours=8))
DAYS = int(os.environ.get("STATS_DAYS", "60"))
G = "https://graph.facebook.com/v21.0"
IG_ID = "17841471492406521"
PAGE_ID = "536983366160288"
YT_CHANNEL = "UCbnaNYMISMefh8TBFzQjv_g"
FIELDS = ["platform", "id", "published_taipei", "title", "link", "media_type", "duration_s",
          "views", "reach", "likes", "comments", "shares", "saves",
          "avg_watch_s", "hold_3s_pct", "full_watch_pct", "data_level", "collected_taipei"]


def now():
    return dt.datetime.now(TPE)


CUTOFF = now() - dt.timedelta(days=DAYS)


class ApiError(Exception):
    pass


def http_json(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        # strip anything that looks like a token before it can reach a log
        body = re.sub(r"access_token=[^&\s\"]+", "access_token=***", body)
        raise ApiError(f"HTTP {e.code} {url.split('?')[0]}: {body[:300]}") from None


def to_tpe(s):
    """ISO time (with +0000 / Z / offset) or unix seconds -> aware datetime in Taipei."""
    if isinstance(s, (int, float)) or (isinstance(s, str) and s.isdigit()):
        return dt.datetime.fromtimestamp(int(s), TPE)
    s = s.replace("Z", "+00:00")
    if re.search(r"[+-]\d{4}$", s):
        s = s[:-2] + ":" + s[-2:]
    return dt.datetime.fromisoformat(s).astimezone(TPE)


def fmt(t):
    return t.strftime("%Y-%m-%d %H:%M")


def short(text, n=60):
    t = " ".join((text or "").split())
    return t[:n]


def num(v):
    if v is None or v == "":
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return ""
    return int(f) if f == int(f) else round(f, 2)


# ---------------- Meta (IG + FB) ----------------

def graph(path, params=None, token=None):
    p = dict(params or {})
    if token:
        p["access_token"] = token
    return http_json(f"{G}/{path}?" + urllib.parse.urlencode(p))


def graph_pages(path, params, token, stop):
    """Follow paging.next until stop(item) is True or pages run out (max 10 pages)."""
    out, url = [], None
    for _ in range(10):
        d = http_json(url) if url else graph(path, params, token)
        for it in d.get("data", []):
            if stop(it):
                return out
            out.append(it)
        url = (d.get("paging") or {}).get("next")
        if not url:
            break
    return out


def page_token(token):
    try:
        pages = graph("me/accounts", {"fields": "id,access_token"}, token).get("data", [])
    except ApiError:
        return token  # token is already the Page token (/me is the Page itself)
    for pg in pages:
        if pg.get("id") == PAGE_ID:
            return pg["access_token"]
    return token  # token may already be the Page token


_bad_metrics = {}


def insights(edge_path, metrics, token, kind):
    """Ask for many metrics at once; if Meta rejects the set, ask one by one and remember the bad ones."""
    bad = _bad_metrics.setdefault(kind, set())
    want = [m for m in metrics if m not in bad]
    vals = {}

    def parse(d):
        for row in d.get("data", []):
            v = (row.get("values") or [{}])[0].get("value")
            if isinstance(v, dict):  # e.g. reactions by type -> total
                v = sum(x for x in v.values() if isinstance(x, (int, float)))
            vals[row["name"]] = v
    try:
        parse(graph(edge_path, {"metric": ",".join(want)}, token))
        return vals, None
    except ApiError as e:
        first = str(e)
        if "(#10)" in first or "(#200)" in first or "permission" in first.lower():
            return {}, first  # missing permission: no point trying one by one
    for m in want:
        try:
            parse(graph(edge_path, {"metric": m}, token))
        except ApiError:
            bad.add(m)
    return vals, None


def collect_ig(basic_tok, ins_tok, collected):
    status = {"ok": False, "level": "basic", "note": ""}
    tok = ins_tok or basic_tok
    media = graph_pages(f"{IG_ID}/media",
                        {"fields": "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count", "limit": 50},
                        tok, lambda it: to_tpe(it["timestamp"]) < CUTOFF)
    rows, perm_err = [], None
    for m in media:
        reel = m.get("media_product_type") == "REELS"
        r = {"platform": "instagram", "id": m["id"], "published_taipei": fmt(to_tpe(m["timestamp"])),
             "title": short(m.get("caption")), "link": m.get("permalink", ""),
             "media_type": "reel" if reel else ("carousel" if m.get("media_type") == "CAROUSEL_ALBUM" else m.get("media_type", "").lower()),
             "likes": num(m.get("like_count")), "comments": num(m.get("comments_count")),
             "data_level": "basic", "collected_taipei": collected}
        if ins_tok and not perm_err:
            mets = ["views", "reach", "saved", "shares"] + (["ig_reels_avg_watch_time", "reels_skip_rate"] if reel else [])
            v, perm_err = insights(f"{m['id']}/insights", mets, ins_tok, "ig_reel" if reel else "ig_feed")
            if v:
                r.update(views=num(v.get("views")), reach=num(v.get("reach")), saves=num(v.get("saved")), shares=num(v.get("shares")),
                         data_level="insights")
                if v.get("ig_reels_avg_watch_time") is not None:
                    r["avg_watch_s"] = num(float(v["ig_reels_avg_watch_time"]) / 1000)
                skip = v.get("reels_skip_rate")
                if skip is not None:
                    skip = float(skip) * (100 if float(skip) <= 1 else 1)
                    r["hold_3s_pct"] = num(round(100 - skip, 1))
        rows.append(r)
    status["ok"] = True
    if ins_tok and not perm_err:
        status["level"] = "insights"
        if _bad_metrics.get("ig_reel"):
            status["note"] = "Meta 不接受的指標：" + ",".join(sorted(_bad_metrics["ig_reel"]))
    elif perm_err:
        status["note"] = "洞察權杖沒有 instagram_manage_insights 權限：" + perm_err[:160]
    else:
        status["note"] = "只有讚數與留言數；觀看數、3 秒留存、平均觀看秒數要等 STATS_META_TOKEN"
    return rows, status


def collect_fb(basic_tok, ins_tok, collected):
    status = {"ok": False, "level": "basic", "note": ""}
    pt = page_token(basic_tok)
    vids = graph_pages(f"{PAGE_ID}/videos",
                       {"fields": "id,created_time,description,title,permalink_url,length,views,likes.summary(true).limit(0),comments.summary(true).limit(0)",
                        "limit": 50},
                       pt, lambda it: to_tpe(it["created_time"]) < CUTOFF)
    ins_pt = page_token(ins_tok) if ins_tok else None
    rows, perm_err = [], None
    for v in vids:
        link = v.get("permalink_url", "")
        r = {"platform": "facebook", "id": v["id"], "published_taipei": fmt(to_tpe(v["created_time"])),
             "title": short(v.get("description") or v.get("title")),
             "link": ("https://www.facebook.com" + link) if link.startswith("/") else link,
             "media_type": "reel" if "/reel/" in link else "video", "duration_s": num(v.get("length")),
             "views": num(v.get("views")),  # legacy count (3-second views); replaced by Reels plays when insights work
             "likes": num(((v.get("likes") or {}).get("summary") or {}).get("total_count")),
             "comments": num(((v.get("comments") or {}).get("summary") or {}).get("total_count")),
             "data_level": "basic", "collected_taipei": collected}
        if ins_pt and not perm_err:
            mets = ["fb_reels_total_plays", "blue_reels_play_count", "post_impressions_unique",
                    "post_video_avg_time_watched", "post_video_social_actions"]
            got, perm_err = insights(f"{v['id']}/video_insights", mets, ins_pt, "fb_video")
            if got:
                plays = got.get("fb_reels_total_plays") or got.get("blue_reels_play_count")
                if plays is not None:
                    r["views"] = num(plays)
                r["reach"] = num(got.get("post_impressions_unique"))
                if got.get("post_video_avg_time_watched") is not None:
                    r["avg_watch_s"] = num(float(got["post_video_avg_time_watched"]) / 1000)
                r["data_level"] = "insights"
        rows.append(r)
    status["ok"] = True
    if ins_pt and not perm_err:
        status["level"] = "insights"
    elif perm_err:
        status["note"] = "洞察權杖沒有 read_insights 權限：" + perm_err[:160]
    else:
        status["note"] = "觀看數是臉書舊版計數（可能偏低）；Reels 播放次數要等 STATS_META_TOKEN"
    return rows, status


# ---------------- YouTube ----------------

def yt_token():
    rt = os.environ.get("STATS_YT_REFRESH_TOKEN", "").strip()
    cid, sec = os.environ.get("YT_CLIENT_ID", "").strip(), os.environ.get("YT_CLIENT_SECRET", "").strip()
    if not (rt and cid and sec):
        return None
    body = urllib.parse.urlencode({"client_id": cid, "client_secret": sec, "refresh_token": rt,
                                   "grant_type": "refresh_token"}).encode()
    return http_json("https://oauth2.googleapis.com/token", body,
                     {"Content-Type": "application/x-www-form-urlencoded"})["access_token"]


def iso_dur(s):
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return ""
    h, mi, se = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + se


def collect_yt_api(tok, collected):
    H = {"Authorization": f"Bearer {tok}"}
    api = "https://www.googleapis.com/youtube/v3/"
    ch = http_json(api + "channels?part=contentDetails&mine=true", headers=H)["items"][0]
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, page = [], ""
    for _ in range(6):
        d = http_json(api + "playlistItems?" + urllib.parse.urlencode(
            {"part": "contentDetails", "playlistId": uploads, "maxResults": 50, "pageToken": page}), headers=H)
        old = False
        for it in d.get("items", []):
            if to_tpe(it["contentDetails"].get("videoPublishedAt") or "1970-01-01T00:00:00Z") < CUTOFF:
                old = True
                continue
            ids.append(it["contentDetails"]["videoId"])
        page = d.get("nextPageToken")
        if old or not page:
            break
    rows = {}
    for i in range(0, len(ids), 50):
        d = http_json(api + "videos?" + urllib.parse.urlencode(
            {"part": "snippet,statistics,contentDetails", "id": ",".join(ids[i:i + 50])}), headers=H)
        for v in d.get("items", []):
            st = v.get("statistics", {})
            rows[v["id"]] = {"platform": "youtube", "id": v["id"], "published_taipei": fmt(to_tpe(v["snippet"]["publishedAt"])),
                             "title": short(v["snippet"].get("title")), "link": f"https://www.youtube.com/shorts/{v['id']}",
                             "media_type": "short", "duration_s": iso_dur(v["contentDetails"].get("duration")),
                             "views": num(st.get("viewCount")), "likes": num(st.get("likeCount")),
                             "comments": num(st.get("commentCount")), "data_level": "api", "collected_taipei": collected}
    note = ""
    try:
        q = {"ids": "channel==MINE", "startDate": CUTOFF.strftime("%Y-%m-%d"), "endDate": now().strftime("%Y-%m-%d"),
             "metrics": "views,averageViewDuration,averageViewPercentage,shares", "dimensions": "video",
             "sort": "-views", "maxResults": 200}
        rep = http_json("https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode(q), headers=H)
        cols = [c["name"] for c in rep.get("columnHeaders", [])]
        for row in rep.get("rows") or []:
            d = dict(zip(cols, row))
            r = rows.get(d.get("video"))
            if r:
                r.update(avg_watch_s=num(d.get("averageViewDuration")), full_watch_pct=num(d.get("averageViewPercentage")),
                         shares=num(d.get("shares")), data_level="analytics")
    except ApiError as e:
        note = "YouTube 分析報表讀不到（平均觀看秒數會空白）：" + str(e)[:160]
    return list(rows.values()), note


def collect_yt_rss(collected):
    raw = urllib.request.urlopen(f"https://www.youtube.com/feeds/videos.xml?channel_id={YT_CHANNEL}", timeout=60).read()
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "m": "http://search.yahoo.com/mrss/"}
    rows = []
    for e in ET.fromstring(raw).findall("a:entry", ns):
        t = to_tpe(e.findtext("a:published", namespaces=ns))
        if t < CUTOFF:
            continue
        vid = e.findtext("yt:videoId", namespaces=ns)
        stats = e.find("m:group/m:community/m:statistics", ns)
        rating = e.find("m:group/m:community/m:starRating", ns)
        rows.append({"platform": "youtube", "id": vid, "published_taipei": fmt(t), "title": short(e.findtext("a:title", namespaces=ns)),
                     "link": f"https://www.youtube.com/shorts/{vid}", "media_type": "short",
                     "views": num(stats.get("views") if stats is not None else None),
                     "likes": num(rating.get("count") if rating is not None else None),
                     "data_level": "public_feed", "collected_taipei": collected})
    return rows


def collect_yt(collected):
    tok = yt_token()
    if tok:
        rows, note = collect_yt_api(tok, collected)
        return rows, {"ok": True, "level": "analytics" if not note else "api", "note": note}
    rows = collect_yt_rss(collected)
    return rows, {"ok": True, "level": "public_feed",
                  "note": "只有最新 15 支的觀看數與讚數（公開資料）；完整數字要等 STATS_YT_REFRESH_TOKEN"}


# ---------------- TikTok ----------------

def collect_tt(collected):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import tiktok_publish as tt  # reuses the publisher's token refresh
    try:
        t = tt.load_token()
    except SystemExit as e:
        raise ApiError(f"TikTok token: {e}") from None
    f = ["item_id", "create_time", "caption", "share_url", "video_duration", "video_views", "likes", "comments",
         "shares", "favorites", "reach", "average_time_watched", "full_video_watched_rate", "video_view_retention"]
    rows, cursor = [], None
    for _ in range(15):
        q = {"business_id": t["open_id"], "fields": json.dumps(f), "max_count": 20}
        if cursor:
            q["cursor"] = cursor
        try:
            d = tt.call("GET", "/business/video/list/", token=t["access_token"], query=q)
        except SystemExit as e:
            raise ApiError(str(e)) from None
        old = False
        for v in d.get("videos", []):
            pub = to_tpe(v["create_time"])
            if pub < CUTOFF:
                old = True
                continue
            ret = {str(x.get("second")): x.get("percentage") for x in v.get("video_view_retention") or []}
            hold = ret.get("3")
            fw = v.get("full_video_watched_rate")
            rows.append({"platform": "tiktok", "id": v["item_id"], "published_taipei": fmt(pub), "title": short(v.get("caption")),
                         "link": (v.get("share_url") or "").split("?")[0], "media_type": "video",
                         "duration_s": num(v.get("video_duration")), "views": num(v.get("video_views")), "reach": num(v.get("reach")),
                         "likes": num(v.get("likes")), "comments": num(v.get("comments")), "shares": num(v.get("shares")),
                         "saves": num(v.get("favorites")), "avg_watch_s": num(v.get("average_time_watched")),
                         "hold_3s_pct": num(round(float(hold) * 100, 1)) if hold is not None else "",
                         "full_watch_pct": num(round(float(fw) * 100, 2)) if fw is not None else "",
                         "data_level": "api", "collected_taipei": collected})
        cursor = d.get("cursor")
        if old or not d.get("has_more"):
            break
    return rows, {"ok": True, "level": "api", "note": ""}


# ---------------- main ----------------

def today_file():
    return os.path.join(OUT, "history", now().strftime("%Y-%m-%d") + ".csv")


def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig so Excel shows Chinese correctly
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})


def cmd_collect():
    collected = fmt(now())
    basic = os.environ.get("META_TOKEN", "").strip() or None  # None inside the Claude env: proxy injects it
    ins = os.environ.get("STATS_META_TOKEN", "").strip() or None
    rows, status = [], {}
    for name, fn in [("instagram", lambda: collect_ig(basic, ins, collected)),
                     ("facebook", lambda: collect_fb(basic, ins, collected)),
                     ("youtube", lambda: collect_yt(collected)),
                     ("tiktok", lambda: collect_tt(collected))]:
        try:
            got, st = fn()
            rows += got
            st["posts"] = len(got)
        except Exception as e:  # one platform failing must not stop the others
            st = {"ok": False, "level": "none", "posts": 0, "note": f"{type(e).__name__}: {str(e)[:300]}"}
        status[name] = st
    rows.sort(key=lambda r: (r["published_taipei"], r["platform"]), reverse=True)
    write_csv(os.path.join(OUT, "latest.csv"), rows)
    write_csv(today_file(), rows)
    with open(os.path.join(OUT, "latest.json"), "w", encoding="utf-8") as f:
        json.dump({"collected_taipei": collected, "days": DAYS, "status": status, "rows": rows}, f, ensure_ascii=False, indent=1)
    print(json.dumps({"collected_taipei": collected, "status": status}, ensure_ascii=False, indent=1))
    return 0 if all(s["ok"] for s in status.values()) else 1


def cmd_due():
    return 1 if os.path.exists(today_file()) else 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("collect", "due"):
        sys.exit(__doc__)
    sys.exit({"collect": cmd_collect, "due": cmd_due}[sys.argv[1]]())
