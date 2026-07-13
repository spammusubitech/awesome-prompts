# Optional Scheduling Dry Run

Scheduling is off by default. Do not pass `--live` unless the user explicitly approves after reviewing the final assets.

## List Channels

```bash
python3 tools/schedule_post.py --list-channels
```

## Dry Run A Carousel

```bash
python3 tools/schedule_post.py \
  --channel-id POSTIZ_CHANNEL_ID \
  --when 2026-07-08T08:30:00 \
  --caption "$(cat workspace/blob-production/carousels/2026-07-05/1-5-habits-that-make-your-life-feel-harder-than-it-needs-to.md)" \
  --media path/to/slide_01.png \
  --media path/to/slide_02.png \
  --media path/to/slide_03.png \
  --media path/to/slide_04.png \
  --media path/to/slide_05.png \
  --media path/to/slide_06.png \
  --media path/to/slide_07.png
```

`schedule_post.py` defaults to dry-run. It emits the request it would send and does not publish.
