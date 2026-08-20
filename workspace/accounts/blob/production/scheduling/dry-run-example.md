# Postiz Dry-Run Examples

Postiz writes are off by default. A Postiz-only draft may be created before
visual approval. TikTok upload, scheduling, and immediate publishing require an
approved `content-manifest.json` whose media and caption hashes still match.

## List Channels

```bash
python3 tools/schedule_post.py --list-channels
```

## Dry Run a Postiz Draft

```bash
python3 tools/schedule_post.py \
  --channel-id POSTIZ_CHANNEL_ID \
  --platform tiktok \
  --mode draft \
  --content-id CONTENT_ID \
  --caption-file path/to/rendered-carousel/caption.txt \
  --media path/to/slide_01.png \
  --media path/to/slide_02.png \
  --media path/to/slide_03.png \
  --media path/to/slide_04.png \
  --media path/to/slide_05.png \
  --media path/to/slide_06.png \
  --media path/to/slide_07.png
```

## Dry Run an Approved Schedule

```bash
python3 tools/content_manifest.py \
  --in-dir path/to/rendered-carousel --approve --approved-by REVIEWER

python3 tools/schedule_post.py \
  --channel-id POSTIZ_CHANNEL_ID \
  --platform tiktok \
  --mode schedule \
  --when 2026-08-08T08:30:00-07:00 \
  --content-id CONTENT_ID \
  --caption-file path/to/rendered-carousel/caption.txt \
  --media path/to/rendered-carousel/slide_01.png \
  --media path/to/rendered-carousel/slide_02.png \
  --media path/to/rendered-carousel/slide_03.png \
  --media path/to/rendered-carousel/slide_04.png \
  --media path/to/rendered-carousel/slide_05.png \
  --media path/to/rendered-carousel/slide_06.png \
  --media path/to/rendered-carousel/slide_07.png \
  --content-manifest path/to/rendered-carousel/content-manifest.json
```

`schedule_post.py` emits the uploads and payload it would use. Add `--live`
only when the requested mode and approval state are intentional.
