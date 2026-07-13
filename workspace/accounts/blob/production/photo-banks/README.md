# Blob Photo Banks

The YouTube transcript's key production trick is to use a local image catalog so post creation is cheap and fast. For Blob, that means Pinterest-style motivational/aesthetic photos with native TikTok text overlays.

Use owned or generated lifestyle images, organized by the carousel topic. The current default style is:

- Slide 1/title: exactly one face-visible image is allowed when a human thumbnail helps the hook.
- Slides 2-7: default to no-person/no-face scenery, room, desk, gear, coffee, phone, or routine detail shots.
- Optional body texture: one or two face-hidden images are okay after slide 1, but only when the face is blocked, turned away, cropped out, or otherwise not the focal point.
- Never use more than one face-visible image in a single carousel.

## Folders

- `hooks/face-visible/`: generic face-visible title-slide options. Use for slide 1 only.
- `exercise/hooks/face-visible/`: running, gym, post-workout, and pilates title-slide options.
- `exercise/body/faceless/`: running routes, tracks, bottles, towels, shoes, lockers, treadmill, and city-step scenery. Use this as the main body bank for exercise carousels.
- `exercise/body/face-hidden/`: gym/elevator/riverside shots where the face is blocked by a phone or hidden. Use sparingly after slide 1.
- `focus-routine/hooks/face-visible/`: non-running title-slide options for airport waiting, bedroom reset, and phone/routine hooks.
- `focus-routine/body/faceless/`: desks, planners, bedsides, coffee, laptop, car/commute objects, and routine details. Use this as the main body bank for productivity, ADHD, doomscrolling, deep work, and morning/night reset carousels.
- `focus-routine/body/face-hidden/`: non-running body texture where the face is hidden. Use sparingly after slide 1.
- `city-social/hooks/face-visible/`: dinner, city, rooftop, cafe, car, and social/lifestyle title-slide options. Use for slide 1 only when the carousel is not exercise-specific.
- `hooks/` and `lifestyle/`: legacy generic banks kept for older render commands.
- `product/`: optional Blob UI screenshots or app-blocking visuals for CTA slides.

## Rules

- Pick the bank that matches the carousel's promise. Exercise hooks should use `exercise/...`; desk, phone, ADHD, focus, and routine hooks should use `focus-routine/...`; going-out/social/city hooks should use `city-social/...`.
- Use a face-visible bank only as `--hook-bank`, never as the body `--image-bank`.
- Use `body/faceless` as the body bank by default. Only point `--image-bank` at a parent `body/` folder when you intentionally want the renderer to mix in a small number of face-hidden body shots.
- Keep most body slides no-person/no-face. If a rendered carousel randomly uses too many face-hidden shots, rerender with `--image-bank` set to that topic's `body/faceless` folder.
- Avoid cheesy stock-photo smiles.
- Avoid copyrighted images you do not have rights to post.
- Prefer your own photos, licensed images, or generated/licensed assets inspired by Pinterest aesthetics.
- Keep images vertical when possible.

The July 12, 2026 ingest manifest is local at:

```text
workspace/accounts/blob/production/photo-banks/ingest-2026-07-12-chatgpt-images.json
```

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

Exercise carousel:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/accounts/blob/production/carousels/2026-07-05 \
  --hook-bank workspace/accounts/blob/production/photo-banks/exercise/hooks/face-visible \
  --image-bank workspace/accounts/blob/production/photo-banks/exercise/body/faceless \
  --style native \
  --require-images
```

Focus/routine carousel:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_render_carousel.py \
  --in-dir workspace/accounts/blob/production/carousels/2026-07-05 \
  --hook-bank workspace/accounts/blob/production/photo-banks/focus-routine/hooks/face-visible \
  --image-bank workspace/accounts/blob/production/photo-banks/focus-routine/body/faceless \
  --style native \
  --require-images
```
