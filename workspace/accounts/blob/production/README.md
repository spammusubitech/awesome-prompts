# Blob Local Workflow

This folder is the Blob-specific production workspace. It is intentionally local and gitignored.

## Repeatable ADHD Native Plug

Use
[`adhd-native-blob-plug-playbook.md`](adhd-native-blob-plug-playbook.md) for
ADHD carousels that recommend an app category, show the matching real Blob
Screen Time UI on the same slide, disclose the founder relationship, and then
return to product-free value. Draft new ones from
[`templates/adhd-native-blob-plug-template.md`](templates/adhd-native-blob-plug-template.md).

The approved structure is `1-3 teach / 4 recommend + prove / 5 disclose / 6-7
return to value`. Do not turn the screenshot into a standalone slide.

## Easy Mode

When `workspace/blob-trendwatch/ideas/YYYY-MM-DD.md` exists and your photo banks have images, run one command:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_make_pack.py \
  --date 2026-07-05 \
  --limit 5
```

That writes:

- carousel specs in `workspace/blob-production/carousels/YYYY-MM-DD/`
- rendered slides in `workspace/blob-production/ready/YYYY-MM-DD-photo-bank/`
- a review dashboard at `workspace/blob-production/ready/latest/index.html`

Then write the local digest:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_digest.py \
  --run-manifest workspace/blob-production/ready/latest/latest-run.json \
  --trend-report workspace/blob-trendwatch/trends/2026-07-08.md \
  --collection-status workspace/blob-trendwatch/trends/2026-07-08-discovery-collection-status.md \
  --competitors-dir workspace/blob-trendwatch/competitors \
  --out-dir workspace/blob-production/ready/latest \
  --brand-name Blob \
  --primary-category "productivity / screen time / self-improvement" \
  --seed-url-file workspace/blob-production/manual-urls/urls.txt \
  --include-keyword "doomscroll,doom scroll,scrolling,screen time,phone addiction,phone,attention,dopamine,focus,productivity,productive,self improvement,selfimprovement,brain,neuroplasticity,routine,morning routine,organized,organised,rewire,deep work,discipline,things to do instead" \
  --max-per-account 2 \
  --fetch-thumbnails \
  --thumbnail-jobs 6 \
  --top-outperformers 12 \
  --top-packs 5
```

That writes:

- `workspace/blob-production/ready/latest/digest.html`
- `workspace/blob-production/ready/latest/digest.md`
- `workspace/blob-production/ready/latest/digest.json`
- `workspace/blob-production/ready/latest/slack-payload.json`

Open `digest.html` first when you want the surfaced dashboard: non-seed outperformers split into video and carousel/photo sections, cached source thumbnails, actual TikTok/Reels/Shorts links when live URLs exist, and post-ready packs with contact-sheet previews. Seed URL files are treated as examples to exclude from ranking; by default, rows from the same seed accounts are excluded too, and eligible rows are capped with `--max-per-account`. Use `--include-seed-accounts` only for QA/debugging. Open `digest.md` when you want the fastest text summary. Open the review dashboard when you want to inspect preview sheets, individual slide PNGs, captions, image prompts, and source specs.

For layout-only testing without photo-bank images, add `--allow-placeholder-images`.

## First-Time Setup

From the repo root:

```bash
python3 -m pip install -r tools/requirements.txt
```

If you do not want to install everything, install only the dependency a tool asks for. The offline generator does not need network keys.

Optional keys live in `tools/.env`:

```bash
cp tools/.env.example tools/.env
```

Fill only the keys you need. Carousel brief generation does not require keys.

## Run A Trendwatch Pass

Prefer category discovery when you want new outperformers beyond the seed examples:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_trendwatch_pass.py \
  --workspace workspace/blob-trendwatch \
  --category-query "doomscrolling" \
  --category-query "screen time" \
  --category-query "phone addiction" \
  --category-query "dopamine detox" \
  --category-query "self improvement productivity" \
  --seed-url-file workspace/blob-production/manual-urls/urls.txt \
  --category-max-total-urls 60 \
  --top 20 \
  --date 2026-07-09-category
```

For reliable category search, add `BRAVE_SEARCH_API_KEY` or `SERPAPI_API_KEY` to `tools/.env`. Without one, the tool falls back to public DuckDuckGo HTML, which often returns an anti-bot challenge instead of usable TikTok links. Category discovery writes a report in `workspace/blob-trendwatch/discovery/` and, when URLs are found, a ranked competitor report in `workspace/blob-trendwatch/competitors/`.

Try account collection first:

```bash
python3 tools/blob_trendwatch_pass.py \
  --handle opal \
  --handle jomoapp \
  --handle onesecapp \
  --handle screenzenapp \
  --count 30
```

For seed-post discovery, use the seed examples only to choose adjacent accounts/topics to mine, then exclude those seed URLs and seed accounts in the digest:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_trendwatch_pass.py \
  --workspace workspace/blob-trendwatch \
  --handle helainezhao \
  --handle neilcousins \
  --handle kayliaee \
  --handle lissaapj \
  --count 30 \
  --top 12 \
  --jobs 4 \
  --force-ytdlp \
  --date 2026-07-08-discovery
```

If a handle is wrong or scraping fails, use manual URLs:

```bash
python3 tools/blob_trendwatch_pass.py \
  --manual-url-file workspace/blob-production/manual-urls/urls.txt
```

Outputs land in:

- `workspace/blob-trendwatch/competitors/`
- `workspace/blob-trendwatch/raw/`
- `workspace/blob-trendwatch/trends/YYYY-MM-DD-collection-status.md`

## Generate Recommendations

After collection, ask Codex:

> Read `workspace/blob-trendwatch/competitors/`, `workspace/blob-trendwatch/experiments.md`, and `workspace/blob-production/style-guide.md`. Update `workspace/blob-trendwatch/trends/YYYY-MM-DD.md` and generate 10 Blob ideas in `workspace/blob-trendwatch/ideas/YYYY-MM-DD.md`.

For the seed pass, this already exists:

```text
workspace/blob-trendwatch/ideas/2026-07-05.md
```

## Generate Carousel Briefs

Generate five production-ready briefs from the latest ideas file:

```bash
python3 tools/blob_carousel_briefs.py --limit 5 --date 2026-07-05 --cta-policy mixed
```

Or target a specific ideas file:

```bash
python3 tools/blob_carousel_briefs.py \
  --ideas-file workspace/blob-trendwatch/ideas/2026-07-05.md \
  --out-dir workspace/blob-production/carousels/2026-07-05 \
  --limit 5 \
  --cta-policy mixed
```

Outputs land in:

```text
workspace/blob-production/carousels/YYYY-MM-DD/
```

Each carousel gets:

- `{slug}.md` for human production
- `{slug}.json` for structured downstream use
- `batch-manifest.json`
- `index.md`

## Render Post-Ready TikTok Slides

Use the bundled Codex Python runtime if your system Python does not have Pillow:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/blob-production/carousels/2026-07-05 \
  --out-root workspace/blob-production/ready/2026-07-05 \
  --style native
```

That creates:

- `slide_01.png` through `slide_07.png`
- `caption.txt`
- `render-manifest.json`
- `preview-contact-sheet.png`

Outputs land in:

```text
workspace/accounts/blob/production/ready/YYYY-MM-DD/{carousel-slug}/
```

If you have local lifestyle photos, choose banks by the carousel topic. Use exactly one face-visible image as the title slide hook, then keep body slides mostly no-person/no-face.

For focus, ADHD, doomscrolling, deep-work, or routine carousels:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/accounts/blob/production/carousels/2026-07-05 \
  --hook-bank workspace/accounts/blob/production/photo-banks/focus-routine/hooks/face-visible \
  --image-bank workspace/accounts/blob/production/photo-banks/focus-routine/body/faceless \
  --style native \
  --require-images
```

For exercise/running carousels:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/accounts/blob/production/carousels/2026-07-05 \
  --hook-bank workspace/accounts/blob/production/photo-banks/exercise/hooks/face-visible \
  --image-bank workspace/accounts/blob/production/photo-banks/exercise/body/faceless \
  --style native \
  --require-images
```

For social/city lifestyle hooks, use `photo-banks/city-social/hooks/face-visible` as the hook bank and pair it with a faceless body bank that matches the actual topic. If you intentionally want one or two face-hidden body images, point `--image-bank` at a topic's parent `body/` folder; otherwise use `body/faceless`.

For post-ready TikToks, use photo banks. Without photo banks, the renderer creates a layout-only fallback so you can review copy and spacing, but the intended final look is native TikTok text over motivational/aesthetic photos.

Each rendered deck also writes `pinterest-inspired-image-prompts.md` so you can source or generate the exact background shots needed for that carousel.

The default native text mode is `stroked`: white TikTok Sans ExtraBold text with black outline and no baked-in TikTok carousel counter. Every renderer mode uses the bundled TikTok Sans family. If readability is impossible on a specific image, rerender with `--native-text-mode stickers` as a fallback.

## Optional Scheduling Dry Run

Do not auto-publish. Use the scheduling dry run only after assets exist and have been reviewed:

```bash
python3 tools/schedule_post.py \
  --channel-id POSTIZ_CHANNEL_ID \
  --when 2026-07-08T08:30:00 \
  --caption "Caption text here" \
  --media path/to/slide_01.png
```

The script is dry-run by default. It only posts if `--live` is passed.

For early TikTok accounts, the transcript-inspired recommendation is: generate drafts, review them, send to phone/Postiz draft, add trending music in TikTok, then post manually while warming the account.

## Output Map

- `workspace/blob-trendwatch/brief.md`: Blob research brief.
- `workspace/blob-trendwatch/production-stack.md`: Tools and production path.
- `workspace/blob-trendwatch/current-plan.md`: What to do next.
- `workspace/blob-trendwatch/competitors/`: Competitor/account notes.
- `workspace/blob-trendwatch/trends/`: Trend reports and collection status.
- `workspace/blob-trendwatch/ideas/`: Dated recommendation files.
- `workspace/blob-trendwatch/experiments.md`: Posted results and learnings.
- `workspace/blob-production/style-guide.md`: Blob creative rules.
- `workspace/blob-production/templates/`: Carousel schema/template.
- `workspace/blob-production/carousels/`: Generated carousel briefs.
- `workspace/blob-production/ready/`: Post-ready slide PNGs and captions.
- `workspace/accounts/blob/production/photo-banks/`: Optional local image banks for hook/body slides.
