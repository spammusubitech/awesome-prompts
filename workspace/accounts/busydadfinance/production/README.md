# Busydadfinance Local Workflow

This folder is the local production workspace for Busydadfinance: personal finance, early retirement, investing, and parent-specific angles.

## Easy Mode

From the repo root:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/busydadfinance_make_pack.py \
  --date 2026-07-07 \
  --limit 5
```

That writes:

- seed signals in `workspace/busydadfinance-trendwatch/trends/YYYY-MM-DD.md`
- ideas in `workspace/busydadfinance-trendwatch/ideas/YYYY-MM-DD.md`
- carousel specs in `workspace/busydadfinance-production/carousels/YYYY-MM-DD/`
- rendered slides in `workspace/busydadfinance-production/ready/YYYY-MM-DD-photo-bank/`
- `workspace/busydadfinance-production/ready/latest/digest.html`
- `workspace/busydadfinance-production/ready/latest/digest.md`
- `workspace/busydadfinance-production/ready/latest/digest.json`
- `workspace/busydadfinance-production/ready/latest/slack-payload.json`
- `workspace/busydadfinance-production/ready/latest/index.html`

If live account/manual URL pulls exist, refresh the digest with seed exclusion and niche filtering:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_digest.py \
  --run-manifest workspace/busydadfinance-production/ready/latest/latest-run.json \
  --trend-report workspace/busydadfinance-trendwatch/trends/2026-07-08.md \
  --collection-status workspace/busydadfinance-trendwatch/trends/2026-07-08-discovery-collection-status.md \
  --competitors-dir workspace/busydadfinance-trendwatch/competitors \
  --out-dir workspace/busydadfinance-production/ready/latest \
  --brand-name Busydadfinance \
  --primary-category "personal finance / early retirement / investing / parent money" \
  --seed-url-file workspace/busydadfinance-production/manual-urls/urls.txt \
  --include-keyword "finance,personalfinance,financetok,money,budget,budgeting,invest,investing,saving,savings,debt,credit,retirement,retire,fire,financial,rich,wealth,income,portfolio,mortgage,card,underconsumption,daycare,family,kid,parent,child" \
  --max-per-account 2 \
  --fetch-thumbnails \
  --thumbnail-jobs 6 \
  --top-outperformers 12 \
  --top-packs 5
```

Open `digest.html` first. It surfaces non-seed outperformer signals split into video and carousel/photo sections, cached source thumbnails, actual TikTok/Reels/Shorts links when live URLs exist, and the post-ready packs with contact-sheet previews. Seed URL files exclude exact posts and, by default, rows from the same seed accounts. Use `--include-seed-accounts` only for QA/debugging.

## Category Discovery

Use category search to discover posts beyond the seed examples:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_trendwatch_pass.py \
  --workspace workspace/busydadfinance-trendwatch \
  --category-query "personal finance" \
  --category-query "budgeting" \
  --category-query "investing for beginners" \
  --category-query "early retirement" \
  --category-query "family finance" \
  --seed-url-file workspace/busydadfinance-production/manual-urls/urls.txt \
  --category-max-total-urls 60 \
  --top 20 \
  --date 2026-07-09-category
```

For reliable category search, add `BRAVE_SEARCH_API_KEY` or `SERPAPI_API_KEY` to `tools/.env`. Public search fallback may be challenged and return zero usable TikTok links.

## Seed-Post Discovery

Use seed posts as examples for adjacent accounts/topics to mine, not as the final outperformer list:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_trendwatch_pass.py \
  --workspace workspace/busydadfinance-trendwatch \
  --handle raitryna \
  --handle angieonabudget \
  --handle steven \
  --handle dollarswithdrew \
  --count 30 \
  --top 12 \
  --jobs 4 \
  --force-ytdlp \
  --date 2026-07-08-discovery
```

When `workspace/busydadfinance-trendwatch/competitors/*.md` contains ranked tables with a `URL` column, `digest.html` turns those URLs into source-post buttons.

## Posting Notes

- Keep investing content educational, not personalized advice.
- Do not claim guaranteed returns or recommend specific securities.
- Captions include an educational disclaimer by default.
- Replace generic lifestyle images with dad/parent finance image-bank assets before posting if the current visuals feel too broad.
