# YouTube Transcript Playbook — Codex + Postiz Carousel Automation

_Added: 2026-07-05_

## What To Borrow For Blob

The transcript describes a low-cost slideshow growth system for a mobile app:

- Build niche TikTok slideshow accounts around an audience/content angle.
- Use local image/photo banks instead of generating every visual from scratch. The visual reference is Pinterest-style motivational/aesthetic photos, not branded editorial graphics.
- Keep strategy docs for each account: role, format, voice, what to avoid, and benchmark examples.
- Generate a sample deck first, then review text spacing, voice, and quality.
- Mix soft CTA posts with no-CTA organic posts so the account does not read like an ad feed.
- Put the app CTA at the end, not throughout the post.
- Use Postiz/Cloudflare-style infrastructure for drafts and storage if desired.
- Warm up each account manually by watching and engaging with niche-aligned content.
- Prefer phone/manual final posting early: open the TikTok draft, add trending music, review caption/hashtags, then post.
- Keep the main app account for higher-effort content; use adjacent faceless niche accounts for volume testing.

## How This Changes Blob's Workflow

Blob should use the same operating model, adapted to its faceless self-improvement style:

1. **Trendwatch decides what to say**
   - Competitors, adjacent productivity creators, comments, and hooks feed `workspace/blob-trendwatch/ideas/YYYY-MM-DD.md`.

2. **Brief generator decides the slide structure**
   - `tools/blob_carousel_briefs.py` turns ideas into 7-slide specs.
   - Default CTA policy is mixed: some decks mention Blob, some are organic trust posts.

3. **Photo banks provide the visual catalog**
   - Hook images: high-quality first-slide faceless visuals.
   - Lifestyle images: desks, notebooks, phone away, walking shoes, nightstand, gym bag, clean bedroom.
   - If no bank exists, `tools/blob_render_carousel.py` can create a layout-only fallback, but final posts should use photo-bank images.

4. **Renderer creates post-ready assets**
   - `slide_01.png` through `slide_07.png`.
   - `caption.txt`.
   - `preview-contact-sheet.png` for quick review.
   - Default style is native: basic TikTok-style overlay text on photos, with no branded top chrome.

5. **Human review stays in the loop**
   - Check cover readability, text spacing, no-face compliance, and CTA cadence.
   - Revise the spec or rerender before scheduling.

6. **Scheduling remains draft-first**
   - Use Postiz dry-runs or drafts.
   - Do not auto-publish.
   - Add trending audio in TikTok during phone review.

## Blob-Specific Account Strategy

- **Main Blob account**: higher-effort product demos, founder/product updates, proof, testimonials, App Store launch moments.
- **Faceless attention-reset account**: self-improvement, screen-time wake-up calls, routine resets, study/focus carousels.
- **Student/deep-work account**: study motivation, focus blocks, phone boundaries, "things to do instead of scrolling."
- **Night reset account**: bedtime doomscrolling, morning recovery, evening routine carousels.

Each account should get its own strategy doc if it becomes active.

## Production Rules

- The first slide must stop the scroll with readable native text overlay and a strong faceless image.
- Slides 2-6 must be useful without Blob.
- Slide 7 can softly plug Blob, but only on CTA-enabled decks.
- No cute mascot-led content.
- No "link in bio" as default CTA.
- No automatic live posting.

## Command Flow

```bash
python3 tools/blob_carousel_briefs.py --limit 5 --cta-policy mixed

/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/blob-production/carousels/2026-07-05 \
  --out-root workspace/blob-production/ready/2026-07-05 \
  --hook-bank workspace/blob-production/photo-banks/hooks \
  --image-bank workspace/blob-production/photo-banks/lifestyle \
  --style native
```

Then review the `preview-contact-sheet.png` files before sending anything to a scheduler.
