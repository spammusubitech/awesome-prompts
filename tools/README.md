# Tools — Automatic UGC Carousels

Universal, composable helper tools the agent calls **on demand** while running
the skills. Each tool is a standalone Python CLI with one job. They share one
contract so the agent can call any of them the same way and chain them together.

## The contract

- **Invoke**: `python3 tools/<name>.py [flags]` (run from repo root).
- **Input**: CLI flags, and/or a JSON payload via `--in <file>` or `--in -` (stdin). Piping works: one tool's `data` feeds the next tool's `--in -`.
- **Output**: exactly ONE JSON object on stdout — an envelope:
  - success → `{"ok": true,  "tool": "<name>", "data": <result>}`
  - error   → `{"ok": false, "tool": "<name>", "error": {"code","message",...}}`
- **Exit code**: `0` success · `1` handled error · `2` bad usage.
- **Logs**: progress goes to **stderr**, never stdout — so stdout stays parseable.
- **Field aliases**: collectors emit different key names (TikTokApi `playCount`, yt-dlp `view_count`, …). All tools normalize via `_common.normalize_video`, so any collector's output pipes into the analytics tools unchanged.
- **Missing deps/keys**: a tool that needs an uninstalled package or an env key returns a clean `missing_dependency` / `missing_env` error (never a traceback). Install from `tools/requirements.txt` as needed.

## Map

Legend: **offline** = no network/keys, runs anywhere · **net** = calls an API · **key** = needs an env secret · **node** = needs Node.js (Remotion).

### Collect — acquire raw data
| Tool | Type | One-liner | Key flags |
|---|---|---|---|
| [`tiktok_account.py`](tiktok_account.py) | net | Pull an account's recent videos + stats (+ top comments). TikTokApi → yt-dlp fallback. | `--handle --count --comments` |
| [`video_metadata.py`](video_metadata.py) | net | Universal single-URL metadata (TikTok/IG/YT). The always-works fallback. | `--url` / `--url-file` |
| [`tiktok_category_discovery.py`](tiktok_category_discovery.py) | net·key* | Discover TikTok post URLs/handles from category queries, excluding seed accounts by default. Works best with Brave Search or SerpAPI. | `--query --provider --seed-url-file --max-total-urls` |
| [`reddit_research.py`](reddit_research.py) | net·key* | Low-volume Reddit submission discovery via web search, retaining canonical permalinks, snippets, provenance, and confidence without crawling Reddit. | `--query --subreddit --recency --provider --out` |
| [`research_cycle.py`](research_cycle.py) | net·key* | Run the configured Reddit + TikTok discovery pass and preserve partial collector results in one dated manifest. **Defaults to `--dry-run`.** | `--config --date --live` |
| [`blob_trendwatch_pass.py`](blob_trendwatch_pass.py) | net | Mine category queries, accounts, or manual URLs into ranked competitor reports for digesting. | `--category-query --handle --manual-url-file --count --jobs --top` |

### Analyze — turn data into signal (offline core)
| Tool | Type | One-liner | Key flags |
|---|---|---|---|
| [`engagement.py`](engagement.py) ⭐ | offline | Video stats → engagement_score, save_rate, ratios, freshness/lifecycle, format-vs-creator-vs-paid attribution. | `--follower-count --account-median --top --now` |
| [`account_stats.py`](account_stats.py) | offline | Aggregate an account → median views, cadence, outliers, paid-amp/shadow signals, size bucket. | `--official-cadence-days` |
| [`decompose_video.py`](decompose_video.py) | net | Download + extract keyframes + thumb-stop frame + transcript, for 7-axis analysis. | `--url/--file --transcribe` |
| [`content_ledger.py`](content_ledger.py) | offline | SQLite source of truth for creative lineage, lifecycle, publications, append-only metric snapshots, and SCALE/ITERATE/KILL/WAIT decisions. | `--db init/register-content/record-publication/record-metrics/decide/show/export-experiments` |
| [`postiz_metrics.py`](postiz_metrics.py) | net·key | Fetch one Postiz post's analytics, normalize provider labels, append a publication/checkpoint-attributed snapshot, and decide the next action. **Defaults to `--dry-run`.** | `--db --content-id --publication-id --platform --post-id --days --live` |
| [`metrics_cycle.py`](metrics_cycle.py) | net·key | Collect the largest due 24h/72h/7d checkpoint across published owned posts; optionally reconcile scheduled releases and Postiz drafts later published by a human from provider evidence. **Defaults to `--dry-run`.** | `--config --now --live --reconcile` |
| [`posting_time_analysis.py`](posting_time_analysis.py) | offline | Compare owned posts at one like-aged checkpoint, normalize by platform/format, and rank confidence-shrunk local weekday/time windows without overfitting sparse cells. | `--config --checkpoint-hours --out` |
| [`next_batch_plan.py`](next_batch_plan.py) | offline | Allocate the next exact batch from final decisions: 60% controlled winner variants, 25% adjacent patterns, 15% new Reddit/TikTok bets. | `--config --size --out` |

### Trends
| Tool | Type | One-liner | Key flags |
|---|---|---|---|
| [`trending_sounds.py`](trending_sounds.py) | net | TikTok Creative Center trending sounds/hashtags by region + window. | `--kind --region --period` |

### Generate — the paid creative steps
| Tool | Type | One-liner | Key flags |
|---|---|---|---|
| [`gen_image.py`](gen_image.py) | net·key | Gemini text→image / image-edit (persona ref, cover bank). No baked text. | `--prompt --ref --out` |
| [`blob_carousel_briefs.py`](blob_carousel_briefs.py) | offline | Blob-specific idea → 7-slide carousel markdown/JSON specs with mixed CTA support. | `--ideas-file --limit --cta-policy` |
| [`blob_render_carousel.py`](blob_render_carousel.py) | offline | Render carousel JSON specs to native TikTok-style 9:16 or 3:4 PNG slides using local photo banks; all modes use bundled TikTok Sans, `tiktok-box` reproduces opaque stepped white boxes with an account-configurable top safe margin, and `phone_mockup` supports scenery-backed app screens. | `--spec/--in-dir --hook-bank --image-bank --style native [--aspect-ratio 3:4]` |
| [`blob_make_pack.py`](blob_make_pack.py) | offline | One-command Blob production pack: latest ideas → specs → rendered slides → `ready/latest/index.html` review dashboard. | `--ideas-file --limit --date` |
| [`blob_manual_pack.py`](blob_manual_pack.py) | offline | Human-gated Blob workflow: approved Markdown copy → JSON specs → optional rendered slides + review page. | `--copy-file --campaign --render` |
| [`content_manifest.py`](content_manifest.py) | offline | Create stable content/experiment IDs, hash rendered assets + caption + typography, enforce TikTok Sans for rendered carousels at approval, bind human approval, and detect drift. | `--in-dir --approve --approved-by --verify` |
| [`blob_digest.py`](blob_digest.py) | offline | Surface non-seed outperformer signals split by video vs carousel/photo, excluding seed accounts by default, with cached source thumbnails, post-ready packs, and a Slack-shaped payload preview. | `--run-manifest --seed-url-file --include-keyword --max-per-account --fetch-thumbnails` |
| [`busydadfinance_make_pack.py`](busydadfinance_make_pack.py) | offline | One-command Busydadfinance seed pack: finance/parent signals → rendered carousel packs → HTML digest; defaults to the reference-matched `tiktok-box` text treatment. | `--date --limit` |
| [`gen_video.py`](gen_video.py) | net·key | Kling (fal.ai) image→video clip. | `--image --prompt --duration` |
| [`caption_composite.py`](caption_composite.py) | offline | Composite bundled TikTok Sans Bold text onto a photo with 15% top/bottom text bands and optional avoid boxes (PIL). Free, re-renderable. | `--image --text --position --avoid-boxes --box` |
| [`render_video.py`](render_video.py) | net·node | Assemble the final 9:16 video: animated **hook (~3s) + app demo**, via Remotion. `--dry-run` to preview props. | `--demo --hook-text --hook-media --hook-seconds --out` |

### Distribute & QA
| Tool | Type | One-liner | Key flags |
|---|---|---|---|
| [`photo_face_audit.swift`](photo_face_audit.swift) | macOS | Run Apple Vision face detection over a private static-image intake and save every flagged bounding box for visual review. | `--in-dir --out --max-pixel-size` |
| [`photo_review_contact_sheets.py`](photo_review_contact_sheets.py) | macOS | Create chronological, labeled contact sheets and a metadata inventory from HEIC/JPEG/PNG photo-bank intake; Quick Look selects the correct primary frame from spatial/multi-image HEIC. | `--in-dir --out-dir --columns --rows --thumbnail-engine` |
| [`photo_primary_frame.swift`](photo_primary_frame.swift) | macOS | Decode the primary frame of multi-image/spatial HEIC files from a source/destination JSON manifest and write TikTok-ready JPEGs through ImageIO. | `--manifest --max-pixel-size --quality` |
| [`busydadfinance_photo_intake.py`](busydadfinance_photo_intake.py) | macOS | Dry-run/apply reviewed Busy Dad Finance phone-photo intake: cohesive date/location body sets, conservative face quarantine, ImageIO primary-frame HEIC conversion, and raw-original archival. | `--date [--bank-root] [--apply]` |
| [`safe_zones.py`](safe_zones.py) | offline | Audit a creative vs 15% text bands, side safe zones, crop-survival, thumbnail readability. | `--image --text-boxes --target-ratio` |
| [`export_to_photos.py`](export_to_photos.py) | macOS | Import an approved carousel into a type-specific Photos album; saves `caption.txt` as slide 1's Photos caption and preserves mobile picker order. **Defaults to `--dry-run`.** | `--in-dir --type --live --approved` |
| [`schedule_post.py`](schedule_post.py) | net·key | Upload media and create a Postiz draft, TikTok upload draft, schedule, or immediate post. Gated modes require an approved content manifest; TikTok AI disclosure is on. **Defaults to `--dry-run`.** | `--list-integrations --channel-id --mode --content-manifest --live` |
| [`schedule_batch.py`](schedule_batch.py) | net·key | Discover format-allowlisted ready manifests, apply only qualified learned timing windows (with configured-slot exploration/fallback), avoid duplicates/collisions/repeated daily covers, and execute the account's explicit Postiz policy. **Defaults to `--dry-run`.** | `--config --limit --now --live` |

## Env keys (only for `key` tools)
`GEMINI_API_KEY` (gen_image) · `FAL_KEY` (gen_video) · `POSTIZ_API_KEY` + optional `POSTIZ_BASE_URL` (Postiz distribution/analytics) · optional `BRAVE_SEARCH_API_KEY` or `SERPAPI_API_KEY` (more reliable Reddit/TikTok discovery).

## Canonical chains

```bash
# 1) Collect → aggregate → per-video analytics (the trendwatch example)
python3 tools/tiktok_account.py --handle stylebudget --count 30 > acct.json
python3 tools/account_stats.py --in acct.json          # -> median, cadence, paid-amp signals
python3 tools/engagement.py --in acct.json \
    --follower-count 42000 --account-median 8000 --top 10   # -> ranked ideation-eligible videos

# 2) Manual fallback when scrapers are blocked
python3 tools/video_metadata.py --url-file urls.txt | python3 tools/engagement.py --in -

# 3) Decompose a winner for 7-axis analysis
python3 tools/decompose_video.py --url <URL> --out ./frames --transcribe

# 4) Produce a carousel slide (free) and QA it before scheduling
python3 tools/gen_image.py --prompt "$(cat prompt.txt)" --ref ref_mia.png --out cover.png
python3 tools/caption_composite.py --image cover.png --text "one blazer, 5 fits" --out slide_01.png
python3 tools/safe_zones.py --image slide_01.png
python3 tools/content_manifest.py --in-dir path/to/rendered-deck --approve --approved-by reviewer
python3 tools/schedule_post.py --channel-id abc --platform tiktok --mode schedule \
    --when 2026-07-02T08:30:00-07:00 --caption-file path/to/rendered-deck/caption.txt \
    --media path/to/rendered-deck/slide_01.png \
    --content-manifest path/to/rendered-deck/content-manifest.json
# Dry-run by default; add --live only after the gate.

# 4b) Manual Blob carousel flow: approved copy → rendered pack
python3 tools/blob_manual_pack.py \
    --copy-file workspace/accounts/blob/production/copy-review/approved/adhd-doomscrolling.md \
    --campaign adhd-doomscrolling \
    --hook-bank workspace/accounts/blob/production/photo-banks/focus-routine/hooks/face-visible \
    --image-bank workspace/accounts/blob/production/photo-banks/focus-routine/body/faceless \
    --render --require-images

# For exercise/running carousels, use:
#   --hook-bank workspace/accounts/blob/production/photo-banks/exercise/hooks/face-visible
#   --image-bank workspace/accounts/blob/production/photo-banks/exercise/body/faceless

# 4c) After visual approval, hand a whole carousel to iCloud Photos
python3 tools/export_to_photos.py --in-dir path/to/approved/carousel  # dry-run
python3 tools/export_to_photos.py --in-dir path/to/approved/carousel --live --approved

# 5) Assemble a hook+demo video (Remotion) — first run auto-installs node deps
python3 tools/render_video.py --demo demo.mp4 --hook-text "your closet before vs after" \
    --hook-media cover.png --brand myapp --out final.mp4   # --dry-run to preview props first

# 6) Recurring closed loop: research → distribute → measure → choose next batch
python3 tools/research_cycle.py --config workspace/accounts/<account>/ops/content-loop.json --live
python3 tools/schedule_batch.py --config workspace/accounts/<account>/ops/content-loop.json  # inspect
python3 tools/schedule_batch.py --config workspace/accounts/<account>/ops/content-loop.json --live
python3 tools/metrics_cycle.py --config workspace/accounts/<account>/ops/content-loop.json --live --reconcile
python3 tools/posting_time_analysis.py --config workspace/accounts/<account>/ops/content-loop.json \
    --out workspace/accounts/<account>/ops/posting-time-analysis.json
python3 tools/next_batch_plan.py --config workspace/accounts/<account>/ops/content-loop.json \
    --size 20 --out workspace/accounts/<account>/ops/next-batch.json
```

### Learned posting windows

`posting_time_analysis.py` converts each recorded publication timestamp into
the account's configured timezone, reports timestamp provenance/confidence, and
compares reach at one fixed checkpoint
(72 hours by default). It analyzes each platform separately, normalizes creative
format mix, shrinks small cells toward neutral, and reports sample coverage,
independent creative groups, exclusions, weekday/time marginals, and joint
weekday×time recommendations. A single viral outlier cannot qualify a window.

When `timing_optimization.enabled` is true, `schedule_batch.py` reads the saved
analysis. It applies only fresh windows that meet the configured high-confidence
sample gates; missing, stale, malformed, cross-platform-ambiguous, or weak data
falls back to `posting_slots` with the reason in the dry-run output. A stable
content-ID sample keeps 20% of scheduled posts in configured exploration slots
by default so the timing model can keep learning. These are observational
associations, so retain controlled timing tests instead of treating them as a
universal best-time rule.

### Postiz modes and approval

- `draft` creates a Postiz-only draft. It may be fed a rendered manifest before visual approval.
- `metrics_cycle.py --live --reconcile` recognizes a draft later published by a human in Postiz when Postiz returns both its release URL and publish timestamp, so owned-post metrics and timing analysis stay connected.
- `platform-draft` uses TikTok's `UPLOAD` method immediately for later completion in TikTok and requires approval. `platform-draft-schedule` queues that same approved upload for a timezone-aware `--when`.
- `schedule` and `now` use direct posting and require approval bound to the content ID, ordered media bytes, normalized caption, and declared carousel typography. Rendered carousels must declare bundled TikTok Sans before approval.
- `schedule_post.py` and `schedule_batch.py` never write to Postiz without `--live`. Ambiguous create timeouts are blocked from automatic retry until the channel is reconciled.

> `render_video.py` needs **Node.js 18+** (it wraps the Remotion project in `tools/remotion/`).
> The first render runs `npm install` there once (Remotion + a headless Chromium).

### Photos album routing

`export_to_photos.py` reads `workspace/photos-export.json` when present. Keep
business-specific account→type mappings there (the workspace is gitignored),
using [`photos_export_config.example.json`](photos_export_config.example.json)
as the generic template. An explicit `--type` or `--album` overrides the
mapping. A live import creates `.photos-export.json` beside the carousel to
prevent accidental duplicate imports; use `--allow-duplicate` only when a
second Photos copy is intentional.

## Adding a tool
Copy the pattern: `import _common as c`, `c.set_tool("name")`, parse args, do one
job, `c.emit(data)` on success / `c.fail(msg, code=...)` on error. Then add a row
to the map above. Keep it single-purpose and JSON-in/JSON-out so it composes.
