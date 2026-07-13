# Automatic UGC Carousels

A local content factory for drafting, reviewing, and rendering post-ready UGC-style TikTok/IG carousel packs. The current workflow is intentionally human-gated: examples or direct text go in, copy gets aligned first, then rendered carousels and bulk-download ZIPs come out.

## Prompts

- [Startup Roast → Action Plan](prompts/startup-roast-review.md) — make an AI agent roast your business using your real data (analytics connectors + web search), then turn the roast into 5 blind spots, a bear case, and an action plan with targets and 30-day checkpoints.
- [Meta Ads — Safe Zones & Policy-Proofing](prompts/meta-ads-safe-zones.md) — the rules to bake into every image-gen prompt for Meta paid creatives: top/bottom platform safe bands, stricter 15% text bands for rendered carousel overlays, 300×300 thumbnail readability, 1:1→4:5 crop survival, personal-attributes policy reworks (how to keep the idea and lose the flag), and how to ship screenshot-style ads without "deceptive UI" strikes.

## Skills

- [Trendwatch](skills/trendwatch/SKILL.md) — a self-bootstrapping agent skill for organic TikTok/Reels growth: mines competitor accounts (including shadow accounts and partnered influencers), decomposes viral videos on 7 axes (thumb-stop ≠ hook), filters out celebrity-tier placements that don't transfer, generates adapted hook ideas mapped to your production stack, and compounds learnings in an experiments log — winners get variant-iterated (message locked, creator/setting varied), losers get killed fast. Drop the folder into your agent's skills directory; on first run it interviews you for 5 strategic questions and auto-discovers the rest.
- [Viral Content Factory](skills/viral-content-factory/SKILL.md) — end-to-end generation of TikTok/IG carousels and mannequin outfit-change videos with AI characters: character archetypes that work (unlikely expert, age-defying, pet judge), Gemini prompt templates with anti-artifact constraints, the anchor-first technique for consistent backgrounds across frames, Kling 3 animation via fal.ai, and a 50+ entry viral hook library organized by mechanic (bait & switch, revenge energy, transformation, save-worthy).
- [Carousel Conveyor](skills/carousel-conveyor/SKILL.md) — the production half of the content system (trendwatch decides WHAT, this produces and schedules it): stand up a recurring AI persona for ~$0.60, then output unlimited carousels at $0. Key ideas: one locked reference selfie → ~6 cover photos (never edit an edit — one hop only), all text composited in PIL not generated, the battle-tested UGC-realism prompt block that kills the "AI gloss" (amateur camera artifacts + unretouched skin + hard negative clause), and a mandatory human gate before anything auto-schedules.

## Tools

Universal, composable CLIs the skills call on demand — collect, analyze, generate, distribute. Every tool is single-purpose, takes JSON/flags, and emits a uniform JSON envelope on stdout, so they chain together (e.g. `tiktok_account.py → account_stats.py → engagement.py`). The offline analytics core (engagement, account-stats) needs no keys or network. Full registry with flags and canonical chains: [`tools/README.md`](tools/README.md).

## Project Layout

Account-specific working files live under `workspace/accounts/`:

- `workspace/accounts/blob/production` — Blob carousel copy, image banks, specs, rendered packs, and review pages.
- `workspace/accounts/blob/trendwatch` — Blob research/discovery files.
- `workspace/accounts/busydadfinance/production` — Busydadfinance specs, rendered packs, and digests.
- `workspace/accounts/busydadfinance/trendwatch` — Busydadfinance research/discovery files.

The older `workspace/blob-production`, `workspace/blob-trendwatch`, `workspace/busydadfinance-production`, and `workspace/busydadfinance-trendwatch` paths are compatibility symlinks. New work should use `workspace/accounts/...`.

## Blob Manual Carousel Workflow

Use this when you already have examples, screenshots, pasted text, or a raw idea and want a human-gated creative loop instead of automated trend discovery.

1. Send Codex the examples/direct text plus the angle, audience, tone, and any required product mention.
2. Codex drafts copy first in the manual template: `workspace/accounts/blob/production/templates/manual-copy-template.md`.
3. Review the copy in chat. Give feedback like "Deck 2 slide 4 is too tame" or "approve all three, make Blob subtler on the CTA."
4. After approval, run `tools/blob_manual_pack.py` to turn the approved Markdown into JSON specs, rendered slides, captions, per-carousel ZIPs, one batch ZIP, and an HTML review page.

Canonical render command:

```bash
python3 tools/blob_manual_pack.py \
  --copy-file workspace/accounts/blob/production/copy-review/approved/adhd-doomscrolling.md \
  --campaign adhd-doomscrolling \
  --hook-bank workspace/accounts/blob/production/photo-banks/focus-routine/hooks/face-visible \
  --image-bank workspace/accounts/blob/production/photo-banks/focus-routine/body/faceless \
  --render --require-images
```

For exercise/running angles, swap in `photo-banks/exercise/hooks/face-visible` and `photo-banks/exercise/body/faceless`. Keep face-visible images for slide 1 only; body slides should mostly be no-person/no-face, with face-hidden shots used sparingly.

Open the review page reported by the command. Each carousel card links to the individual slide PNGs and `slides.zip`; the page header links to `all-carousel-slides.zip` for downloading the whole batch at once.
