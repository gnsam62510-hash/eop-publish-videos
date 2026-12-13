#!/usr/bin/env python3
"""GitHub Actions only: unpack the single secret EOP_PUBLISH_SECRETS (a JSON object) into env vars.

Keys: META_PAGE_TOKEN, YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN, TIKTOK_APP_ID, TIKTOK_APP_SECRET,
TIKTOK_REFRESH_TOKEN, TIKTOK_OPEN_ID. Every value is masked in the logs; nothing is printed.
"""
import json, os, sys, tempfile

raw = os.environ.get("EOP_PUBLISH_SECRETS", "").strip()
if not raw:
    sys.exit("secret EOP_PUBLISH_SECRETS is missing: add it in Settings > Secrets and variables > Actions")
try:
    s = json.loads(raw)
except ValueError:
    sys.exit("secret EOP_PUBLISH_SECRETS is not valid JSON: paste the whole text again, including { and }")
need = ["META_PAGE_TOKEN", "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
        "TIKTOK_APP_ID", "TIKTOK_APP_SECRET", "TIKTOK_REFRESH_TOKEN", "TIKTOK_OPEN_ID"]
miss = [k for k in need if not str(s.get(k, "")).strip()]
if miss:
    sys.exit("EOP_PUBLISH_SECRETS is missing: " + ", ".join(miss))
for k in need:
    v = str(s[k]).strip()
    print(f"::add-mask::{v}")
tok_file = os.path.join(tempfile.mkdtemp(), "tiktok_token.json")
# access_expires_at 0 -> tiktok_publish.py refreshes the short-lived access token on first use
json.dump({"refresh_token": s["TIKTOK_REFRESH_TOKEN"].strip(), "open_id": s["TIKTOK_OPEN_ID"].strip(), "scope": "",
           "access_token": "", "access_expires_at": 0, "refresh_expires_at": 0}, open(tok_file, "w"))
with open(os.environ["GITHUB_ENV"], "a") as f:
    for k in need[:6]:
        f.write(f"{k}={str(s[k]).strip()}\n")
    f.write(f"TIKTOK_TOKEN_FILE={tok_file}\n")
