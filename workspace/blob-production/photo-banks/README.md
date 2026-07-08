# Blob Photo Banks

The YouTube transcript's key production trick is to use a local image catalog so post creation is cheap and fast. For Blob, that means Pinterest-style motivational/aesthetic photos with native TikTok text overlays.

Use faceless, aesthetic, lifestyle images only.

## Folders

- `hooks/`: strongest first-slide images. Clean desk, phone face-down, nightstand, study setup, moody room, walking shoes, gym bag.
- `lifestyle/`: body-slide images. Journaling, coffee, laptop, books, bedroom reset, cleaning, exercise, walking, deep work.
- `product/`: optional Blob UI screenshots or app-blocking visuals for CTA slides.

## Rules

- No visible faces as the focal point.
- Avoid cheesy stock-photo smiles.
- Avoid copyrighted images you do not have rights to post.
- Prefer your own photos, licensed images, or generated/licensed assets inspired by Pinterest aesthetics.
- Keep images vertical when possible.

## Pinterest-Inspired Board Ideas

- `phone away aesthetic`
- `study desk aesthetic no face`
- `morning routine journal coffee`
- `nightstand book lamp phone`
- `clean bedroom reset aesthetic`
- `walking shoes by door aesthetic`
- `gym bag water bottle no face`
- `deep work laptop notebook`
- `dopamine detox aesthetic`
- `faceless productivity lifestyle`

## Rendering With Banks

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/blob-production/carousels/2026-07-05 \
  --hook-bank workspace/blob-production/photo-banks/hooks \
  --image-bank workspace/blob-production/photo-banks/lifestyle \
  --style native \
  --require-images
```
