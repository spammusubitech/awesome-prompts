# Pinterest-Inspired Photo Sourcing For Blob

Use Pinterest as a visual reference system, not as a free-for-all repost library. Save the style language, then use owned photos, licensed photos, or generated assets you can post.

## Board Structure

### Hook Photos
First-slide images need the strongest thumb-stop potential.

Search/reference phrases:
- phone face down on journal aesthetic
- doomscrolling nightstand phone glow no face
- study desk coffee notebook phone aesthetic
- clean girl productivity desk no face
- morning routine journal laptop phone away
- dark bedroom book lamp phone across room

### Body Photos
Body slides can be calmer and more repetitive.

Search/reference phrases:
- faceless journaling coffee aesthetic
- walking shoes by door morning routine
- gym bag water bottle no face
- bedroom reset aesthetic no face
- deep work laptop notebook
- clean kitchen reset no face
- reading instead of scrolling aesthetic

### CTA / Product Photos
Final slides can use a phone or Blob UI, but keep it subtle.

Search/reference phrases:
- phone on desk minimal aesthetic
- app blocker phone mockup aesthetic
- phone across room night routine
- focus timer desk aesthetic

## Image Direction

- Vertical 9:16 when possible.
- No visible face as the subject.
- Soft neutral color palette.
- Realistic phone/lifestyle photography.
- Slightly imperfect and native-feeling, not glossy stock.
- Leave empty visual space for TikTok text overlays.
- No text baked into the source photo.

## Safe Use

- Best: shoot your own photos based on the boards.
- Also good: licensed stock or generated images.
- Be careful: random Pinterest images may not be cleared for reposting.

## Rendering

Put images here:

```text
workspace/blob-production/photo-banks/hooks/
workspace/blob-production/photo-banks/lifestyle/
workspace/blob-production/photo-banks/product/
```

Then render:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/blob-production/carousels/2026-07-05 \
  --hook-bank workspace/blob-production/photo-banks/hooks \
  --image-bank workspace/blob-production/photo-banks/lifestyle \
  --style native \
  --require-images
```
