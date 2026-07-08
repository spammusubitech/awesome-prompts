# Manual URL Fallback

Use this folder when TikTok or Instagram account scraping is blocked.

1. Put one direct post URL per line in `urls.txt`.
2. Run:

```bash
python3 tools/blob_trendwatch_pass.py \
  --manual-url-file workspace/blob-production/manual-urls/urls.txt
```

3. Review the generated file in `workspace/blob-trendwatch/competitors/`.
4. Ask Codex to synthesize updated trends and ideas from the new competitor/manual URL file.

The fallback still runs the offline engagement scoring path. It just skips account-level collection.
