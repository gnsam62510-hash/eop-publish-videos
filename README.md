# eop-publish-videos
Approved EOP videos and IG carousels waiting to be posted (deleted after posting).

## 定時發佈（不經過 Claude）
GitHub Actions（`.github/workflows/publish.yml`）每 5 分鐘看一次排隊區（機器人自己接力醒著，不靠 GitHub 內建排程），時間到了就直接呼叫各平台官方介面發文，不用 Claude、不耗額度。

- **排隊區**：倉庫根目錄每個有 `job.json` 的資料夾就是一則待發，`publish_at` 是台北時間（例 `"2026-12-14 12:00"`）。到點後約 5 分鐘內發出。
  - 影片：`<slug>/reel.mp4`、`cover.png`、各平台文案 txt、`job.json`（格式同 `tools/publish_all.py`）。
  - IG 限時動態：`<slug>/story_N.jpg`、`job.json`（`"kind": "story"`，只發 IG，不能帶連結貼紙）。
  - IG 圖文：`<slug>/carousel_XX.jpg`、`ig_caption.txt`、`job.json`（`"kind": "carousel"`, `"ai_images"`）。
    素材包裡有 `alt_texts.txt`（一行一張圖）時，`stage.py` 會寫進 `job.json` 的 `alt_texts`，機器人發 IG 時每張圖帶上替代文字；沒有就照舊。
  - 排進去：`python3 tools/stage.py video|carousel|move|cancel ...`，再 push 到 main。
- **發完**：`posted/<slug>.json` 記下各平台連結，素材資料夾自動刪掉。
- **出錯**：寫 `<slug>/FAILED.json`、開一個 GitHub issue（會寄信）、這輪標紅。不會自己重發，避免重複發文。修好後刪掉 FAILED.json，下一輪只補發失敗的平台。
- **擋下來不發的情況**：AI 短劇排了 IG、AI 短劇 FB 文案沒有「AI 生成」、AI 畫的圖文說明欄沒有「圖片為 AI 生成」、平台不是 IG/FB/YouTube/TikTok（影片不發 Threads）、缺檔、比原定時間晚 3 小時以上。
- **機器人只抓要發的影片**：機器人開工時只下載文字檔（約 10 MB），影片和圖片留在 GitHub 上，時間到了才把那一支的檔案抓下來（`scheduler.py` 的 `bring`，抓不到就改用網址發）。以前每次開工都抓全部影片和全部歷史（2027/1/2 是 8 GB、4 分鐘，而且影片越多越久）；在 GitHub 的機器上實測，現在 2 秒、12 MB，抓一支影片 1 秒。自己電腦上的完整倉庫照舊，不受影響。
- **連線檢查**：push 任何檔案到 `requests/`，機器人會跑三個平台的不發文檢查，結果寫在 `status/last_check.json`。
- **金鑰**：只有一個 GitHub Secret `EOP_PUBLISH_SECRETS`（JSON），由 `tools/ci_env.py` 拆開並在紀錄中遮蔽。

`tools/` holds the posting scripts (Meta Graph API, YouTube Data API, TikTok Accounts API). The step-by-step workflow for the publishing role lives in the private repo `eop-ai-social` (發佈員工工作流程.md). Do not delete the `tiktok….txt` file at the root (TikTok URL verification).
