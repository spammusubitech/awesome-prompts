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

Open `digest.html` first. It surfaces outperformer signals, actual TikTok/Reels/Shorts links when live URLs exist, and the post-ready packs with contact-sheet previews.

## Current Limitation

The first Busydadfinance run is seed-only. It does not contain live TikTok links yet. Add direct post URLs or account pulls before treating the signal section as true outperformer evidence.

When `workspace/busydadfinance-trendwatch/competitors/*.md` contains ranked tables with a `URL` column, `digest.html` turns those URLs into source-post buttons.

## Posting Notes

- Keep investing content educational, not personalized advice.
- Do not claim guaranteed returns or recommend specific securities.
- Captions include an educational disclaimer by default.
- Replace generic lifestyle images with dad/parent finance image-bank assets before posting if the current visuals feel too broad.
