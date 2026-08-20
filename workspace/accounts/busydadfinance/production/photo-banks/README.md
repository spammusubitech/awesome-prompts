# Busy Dad Finance Photo Intake

These private, gitignored banks implement photo policy
`busy-dad-private-static-scenes-v1`. The automatic builder reads only the two
approved roots below; files left in `inbox/` or `quarantine/` are never used.

## Non-negotiable privacy and media rules

1. Every cover must show Dad and his daughter together, photographed from
   behind. Neither face may be visible.
   Prefer compositions with enough open space to place a headline without
   covering either person's head; text-over-head covers fail the final visual
   gate even when the underlying photo is otherwise approved.
2. Dad's face and his daughter's face must never appear anywhere in a
   carousel. If either face is visible, leave the image in
   `quarantine/family-faces/`. Avoid prominent identifiable bystanders where
   practical, but incidental background people are not an automatic rejection.
3. Use static images only. Turn Live Photo off before shooting when practical.
   Never put `.mov`, `.mp4`, or another video/Live Photo companion in an
   approved bank; the builder fails closed if one is present.
4. Every new import must be visually reviewed before it moves out of `inbox/`.
   The final contact-sheet review checks the family no-face rule again before
   approval.

## Folder workflow

- `inbox/` — selective iCloud Drive, AirDrop, or ZIP intake. Never rendered.
- `hooks/back-facing-dad-and-daughter/<scene-set>/` — approved cover images only.
- `lifestyle/approved/<theme-family>/<scene-set>/` — approved body images that
  do not show Dad's or his daughter's face.
- `quarantine/family-faces/` — anything confirmed to show Dad's or his
  daughter's face.
- `quarantine/face-review/` — conservative automated face detections awaiting
  a human keep/reject decision; never rendered.
- `quarantine/cover-policy/` — images that do not meet the cover composition
  rule; never rendered.
- `quarantine/motion/` — Live Photo companions and other videos; never
  rendered.
- `archive/raw-heic/` — non-rendering cover originals retained after their
  reviewed primary frame is converted to an approved JPEG.

Examples with matching scene-set names:

```text
hooks/back-facing-dad-and-daughter/grocery-store-aug/
lifestyle/approved/ordinary/grocery-store-aug/

hooks/back-facing-dad-and-daughter/san-diego-trip/
lifestyle/approved/travel/san-diego-trip/
```

Matching leaf-folder names let the builder pair the cover with the body set.

## Theme and cohesion guideline

- Ordinary-life topics generally prefer `ordinary/` sets such as parks,
  libraries, grocery stores, errands, neighborhoods, and home life.
- Travel, income, freedom, retirement, and aspirational topics generally prefer
  `travel/`, `scenery/`, beach, city, hotel, airport, and attraction sets.
- Prefer one shoot, place, city, or ambience for all seven slides. A grocery
  carousel should stay in the grocery store; a beach carousel at the beach; a
  city carousel within that city's ambience and attractions.
- This is a soft rule. The builder uses other approved sets as fallback when a
  matched set is too small. Human judgment at review wins.

Aim for at least one approved cover plus six body images in each scene set for
a completely cohesive seven-slide carousel.

## Getting selected photos off an iPhone

This does not require syncing the Photos library:

1. In the iPhone album, tap **Select → Select All → Share → Save to Files**.
2. Choose **iCloud Drive → Busy Dad Finance Intake**.
3. On the Mac, open **Finder → iCloud Drive → Busy Dad Finance Intake**.
4. Move the files into this bank's `inbox/`, or tell Codex where the folder is.
5. Codex reviews privacy, converts HEIC stills when needed, discards Live Photo
   motion companions, assigns theme/scene folders, and moves only approved
   static images into the two renderer roots.

Accepted approved formats are `.jpg`, `.jpeg`, `.png`, and `.webp`. Owned
images only. Vertical photos are ideal; other orientations are cropped to 9:16.
