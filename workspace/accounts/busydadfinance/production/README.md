# Busydadfinance Local Workflow

This folder is the local production workspace for Busydadfinance: personal finance, early retirement, investing, and parent-specific angles.

Rendered packs default to a 1080×1440 (3:4) canvas and
`--native-text-mode tiktok-box`: official TikTok Sans
SemiBold in opaque, smoothly connected white stepped backgrounds calibrated
from the account's native TikTok references. Near-equal lines share one edge;
only meaningful width changes create a step, and both its outer and concave
inner corners are smoothly rounded. The native boxes preserve slightly more
vertical breathing room without loosening the text baselines.
The first text box may not start above 14% of the canvas height, keeping more
photo breathing room at the top.
Pass another mode explicitly only for a controlled style test.

The approved renderer is versioned as `tiktok-native-white-box-v3` in every
render manifest. Photo handling is versioned as
`busy-dad-private-static-scenes-v1`. Busy Dad Finance uses only reviewed,
family-face-safe static images from its own approved banks.

Every selected photo receives the locked `tiktok-cinefilm-50-v2` treatment
after the 3:4 crop and before any text is drawn. This preset is calibrated from
six exact original-to-posted photo pairs to emulate TikTok's **Cinefilm filter
at 50%**. V2 preserves the calibrated tone curve and adds a cross-channel 3D
color correction so warm subjects receive Cinefilm's richer amber treatment
without pushing neutral whites and grays too warm. Do not apply Cinefilm again
inside TikTok; doing so would double the treatment. The preset name and
strength are written into each render manifest.

## Locked Editorial Rules

These defaults come from the August 2026 audit of the account's published
carousels. The core promise is: **build wealth without making family life
miserable**.

- Prioritize a clear tension: show how an apparently responsible money behavior
  can cost time, flexibility, family presence, or mental bandwidth. Liquidity,
  career/income leverage, and one large financial lever are strong secondary
  angles. Deprioritize generic tips and broad listicles with no tension.
- One carousel makes one argument. Every body slide advances that argument by
  one step; do not combine unrelated mortgage, budgeting, investing, and travel
  advice in the same deck.
- Covers should usually be a 7–16 word declarative hook framed as “responsible
  behavior → hidden cost” or “wealth goal → dad-life constraint.” Longer cover
  copy must earn its space with a concrete number, dollar amount, percentage,
  or specific cause-and-effect mechanism. Do not open with defensive framing
  such as “people always assume…”.
- Treat the account's past winners as the default hook model. The cover should
  name a recognizable financial decision or dad-life event—mortgage rate,
  dollar purchase, savings percentage, weekend errand, sick day, or time with a
  child—and make its tradeoff explicit. Numbers such as `$8`, `$40`, `40%`, or
  `six months` are preferred when they are honest and central to the argument.
  Reject slogan-like premises such as “think about money less,” “build a calmer
  system,” or “make a plan that survives hard weeks” until they name the actual
  behavior, consequence, or event. A viewer should understand both the concern
  and the promised reframe from slide 1 alone.
- Specificity is necessary but not sufficient. Reject a flat conclusion even
  when it includes a dollar amount or recognizable behavior—for example,
  “X matters more than Y,” “X is not building wealth,” or “X will not make you
  rich.” A winning cover must create an open loop through at least one proven
  account structure: a direct “how to X without Y” promise; a stop-doing
  command with a consequence; a sarcastic payoff with a number; responsible
  actions already completed followed by earned permission; an admirable money
  behavior that creates a hidden family cost; or an irreversible dad-life/time
  tradeoff. The first slide should make the viewer need the explanation, not
  merely agree with the conclusion.
- Some covers should use a short scroll-stopping label above the main hook when
  the idea is genuinely contrarian, surprising, confessional, or benefits from
  an immediate personal-finance/dad-finance identity cue. Examples include
  “Unpopular personal finance opinion:”, “Dad finance hot take:”, “A money rule
  I ignore:”, and “This sounds financially irresponsible:”. Render the label as
  its own native white-box text block immediately above the hook. The label is
  framing, not the premise: the main hook must remain specific and compelling
  if the label is removed. Use labels selectively (normally no more than two in
  a five-carousel batch), avoid repeating the same label, and never place them
  on consecutive covers unless running a deliberate format test.
- Author a scroll-stopping label and its hook as two separate text blocks, using
  a double line break between them (for example, `Unpopular personal finance
  opinion:\n\nTake the family trip.`). Never let the label run directly into the
  hook as one wrapped paragraph.
- Avoid auto-wraps that leave a single orphan word on the final line. Rebalance
  the wrap or reduce the type size until the final line contains at least two
  words; intentional one-word list items are exempt.
- Short cover treatments of three rendered lines or fewer should be centered
  around the upper-third axis of the image. This is a cover-specific default,
  not a body-slide rule. Protected heads, the 14% safe-top margin, and explicit
  placement instructions still take priority.
- Cover text must never overlap Dad's head or his daughter's head. Treat either
  silhouette as protected space even though both people face away from camera.
  Prefer a cover with natural negative space; otherwise add normalized
  `subject_boxes`/`avoid_regions` to the cover slide so the renderer repositions
  the headline. A scroll-stopping label is part of the same protected layout and
  may not push the hook above the safe-top margin. If no clean placement exists,
  shorten/remove the label or choose another cover rather than accepting an
  obstruction.
- Prefer at most 30 words and two text blocks on a body slide. A third block is
  for a compact, concrete list—not another paragraph. Preserve legibility over
  squeezing in one more idea.
- Use 7–9 slides when the argument supports them; never add filler to reach a
  count.
- The final slide must close the thesis with a memorable standalone reframe. A
  save/send prompt or direct question is optional. Never use a generic “follow
  for more” CTA.
- Voice is plainspoken, slightly contrarian, dad-specific, and free of emojis
  and marketing language. Captions use two short paragraphs: thesis, then
  practical nuance, with an optional direct question. Never publish a
  hashtag-only caption, repeat every slide, or over-defend the premise.

The machine-readable copy defaults live under `creative_policy` in
`ops/content-loop.json`; forbidden generic follow CTAs are rejected at render
time.

## Add Photos From Your Phone

New phone files go to [`photo-banks/inbox/`](photo-banks/inbox/) first. Covers
are approved only into
[`hooks/back-facing-dad-and-daughter/`](photo-banks/hooks/back-facing-dad-and-daughter/),
and family-face-safe body images only into
[`lifestyle/approved/`](photo-banks/lifestyle/approved/). See the
[`photo-banks` intake guide](photo-banks/README.md) for privacy, static-image,
scene-cohesion, and iCloud Drive rules.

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
- Every carousel requires a substantive caption. The renderer then appends the
  locked Busy Dad Finance hashtag block: `#finance #personalfinance #moneytips
  #investing #dadlife`. These are the only hashtags allowed unless a new tag is
  first verified as established/high-volume and added to the approved set.
- Never add boilerplate such as “educational only” or “not financial advice.”
  Keep the content accurate and non-personalized without stating the obvious.
- Replace generic lifestyle images with dad/parent finance image-bank assets before posting if the current visuals feel too broad.
