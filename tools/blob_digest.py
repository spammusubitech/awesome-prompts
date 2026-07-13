#!/usr/bin/env python3
"""blob_digest - surface Blob outperformer signals and ready packs locally.

This tool reads the latest `blob_make_pack.py` run manifest and writes a local
digest for review. It does not send network requests. The Slack payload is a
file-shaped preview so the message can be reviewed before a webhook is wired.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import mimetypes
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ACCOUNT_ROOT = REPO_ROOT / "workspace" / "accounts" / "blob"
DEFAULT_READY_LATEST = DEFAULT_ACCOUNT_ROOT / "production" / "ready" / "latest"
DEFAULT_TRENDWATCH = DEFAULT_ACCOUNT_ROOT / "trendwatch"


def rel(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def resolve_repo_path(value: str | None, default: Path | None = None) -> Path | None:
    if value is None:
        return default
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


def read_text(path: Path | None) -> str:
    if not path or not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def read_json(path: Path) -> dict:
    if not path.exists():
        c.fail(f"Run manifest not found: {rel(path)}", code="not_found")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        c.fail(f"Run manifest is not valid JSON: {exc}", code="bad_input")


def markdown_section(markdown: str, heading: str) -> str:
    pattern = re.compile(rf"^##\s+{re.escape(heading)}\s*$", re.MULTILINE)
    match = pattern.search(markdown)
    if not match:
        return ""
    start = match.end()
    next_heading = re.search(r"^##\s+", markdown[start:], flags=re.MULTILINE)
    end = start + next_heading.start() if next_heading else len(markdown)
    return markdown[start:end].strip()


def parse_numbered_items(section: str) -> list[dict]:
    items: list[dict] = []
    for line in section.splitlines():
        line = line.strip()
        match = re.match(r"^\d+\.\s+\*\*(.+?)\*\*:?\s*(.*)$", line)
        if match:
            items.append({
                "title": match.group(1).strip(),
                "why": match.group(2).strip(),
            })
            continue
        match = re.match(r"^\d+\.\s+(.+)$", line)
        if match:
            items.append({"title": match.group(1).strip(), "why": ""})
    return items


def parse_bullet_items(section: str) -> list[str]:
    items: list[str] = []
    for line in section.splitlines():
        line = line.strip()
        if line.startswith("- "):
            items.append(line[2:].strip())
    return items


def split_table_row(line: str) -> list[str]:
    return [part.strip() for part in line.strip().strip("|").split("|")]


def canonical_url(url: str | None) -> str:
    value = (url or "").strip()
    if not value:
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return value.split("?", 1)[0].rstrip("/")
    if not parts.scheme or not parts.netloc:
        return value.split("?", 1)[0].rstrip("/")
    return urlunsplit((
        parts.scheme.lower(),
        parts.netloc.lower(),
        parts.path.rstrip("/"),
        "",
        "",
    ))


def account_from_url(url: str | None) -> str:
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return ""
    host = parts.netloc.lower()
    segments = [segment for segment in parts.path.split("/") if segment]
    if "tiktok.com" in host and segments:
        first = segments[0]
        if first.startswith("@"):
            return first[1:].lower()
    return ""


def post_format_from_url(url: str | None) -> str:
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return "unknown"
    host = parts.netloc.lower()
    path = parts.path.lower()
    if "tiktok.com" in host:
        if "/photo/" in path:
            return "carousel"
        if "/video/" in path:
            return "video"
    if "instagram.com" in host:
        if "/reel/" in path:
            return "video"
        if "/p/" in path:
            return "carousel"
    if "youtube.com" in host and "/shorts/" in path:
        return "video"
    return "unknown"


def format_bucket(post_format: str) -> str:
    if post_format == "video":
        return "videos"
    if post_format == "carousel":
        return "carousels"
    return "unknown"


def format_label(post_format: str | None) -> str:
    labels = {
        "video": "Video",
        "carousel": "Carousel / photo post",
        "unknown": "Unknown format",
    }
    return labels.get(post_format or "unknown", "Unknown format")


def load_seed_context(paths: list[Path]) -> tuple[set[str], set[str]]:
    seed_urls: set[str] = set()
    seed_accounts: set[str] = set()
    for path in paths:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if not value or value.startswith("#"):
                continue
            seed_urls.add(canonical_url(value))
            account = account_from_url(value)
            if account:
                seed_accounts.add(account)
    return seed_urls, seed_accounts


def parse_metric(value: str | None) -> float:
    if value is None:
        return 0.0
    clean = str(value).strip().replace(",", "")
    if clean.endswith("%"):
        clean = clean[:-1]
    try:
        return float(clean)
    except ValueError:
        return 0.0


def row_sort_key(item: dict) -> tuple[float, float, int]:
    freshness_weight = {
        "rising": 3,
        "peak": 2,
        "evergreen-structure-only": 1,
    }.get(str(item.get("freshness", "")).lower(), 0)
    return (
        parse_metric(item.get("engagement")),
        parse_metric(item.get("views")),
        freshness_weight,
    )


def normalize_keywords(values: list[str]) -> list[str]:
    keywords: list[str] = []
    for value in values:
        for part in value.split(","):
            clean = part.strip().lower()
            if clean:
                keywords.append(clean)
    return list(dict.fromkeys(keywords))


def matches_keywords(item: dict, keywords: list[str]) -> bool:
    if not keywords:
        return True
    haystack = " ".join([
        str(item.get("hook") or ""),
        str(item.get("url") or ""),
        str(item.get("attribution") or ""),
    ]).lower()
    return any(keyword in haystack for keyword in keywords)


def apply_account_cap(rows: list[dict], limit: int, max_per_account: int) -> tuple[list[dict], list[dict], list[dict]]:
    if max_per_account <= 0:
        return rows[:limit], [], rows[limit:]
    selected: list[dict] = []
    account_capped: list[dict] = []
    overflow: list[dict] = []
    counts: dict[str, int] = {}
    for idx, item in enumerate(rows):
        account = item.get("account") or item.get("source") or "unknown"
        if counts.get(account, 0) >= max_per_account:
            account_capped.append(item)
            continue
        selected.append(item)
        counts[account] = counts.get(account, 0) + 1
        if len(selected) >= limit:
            overflow.extend(rows[idx + 1:])
            break
    return selected, account_capped, overflow


def parse_ranked_tables(
    competitors_dir: Path,
    limit: int,
    seed_urls: set[str] | None = None,
    seed_accounts: set[str] | None = None,
    exclude_seed_accounts: bool = True,
    max_per_account: int = 2,
    include_keywords: list[str] | None = None,
) -> tuple[list[dict], list[dict], list[dict], int, int, int]:
    if not competitors_dir.exists():
        return [], [], [], 0, 0, 0

    rows: list[dict] = []
    excluded_seed_urls: list[dict] = []
    excluded_seed_accounts: list[dict] = []
    keyword_filtered = 0
    seed_urls = seed_urls or set()
    seed_accounts = seed_accounts or set()
    include_keywords = include_keywords or []
    live_candidate_count = 0
    for path in sorted(competitors_dir.glob("*.md")):
        lines = path.read_text(encoding="utf-8").splitlines()
        table_header: list[str] | None = None
        for line in lines:
            if not line.startswith("|"):
                table_header = None
                continue
            cells = split_table_row(line)
            if any(cell.lower() == "rank" for cell in cells) and any(cell.lower() == "url" for cell in cells):
                table_header = [cell.lower() for cell in cells]
                continue
            if table_header is None or set(cells) <= {"---", "---:", ":---"}:
                continue
            if not any("http" in cell for cell in cells):
                continue
            data = dict(zip(table_header, cells))
            url = data.get("url", "")
            account = account_from_url(url)
            item = {
                "source": rel(path),
                "account": account,
                "rank": data.get("rank", ""),
                "date": data.get("date", ""),
                "url": url,
                "canonical_url": canonical_url(url),
                "views": data.get("views", ""),
                "engagement": data.get("engagement", ""),
                "freshness": data.get("freshness", ""),
                "attribution": data.get("attribution", ""),
                "hook": data.get("hook/caption", "") or data.get("caption", ""),
                "post_format": post_format_from_url(url),
                "why": "Ranked source from the local competitor/manual URL table.",
                "type": "live_ranked_post",
            }
            live_candidate_count += 1
            if item["canonical_url"] in seed_urls:
                excluded_seed_urls.append(item)
                continue
            if exclude_seed_accounts and account and account in seed_accounts:
                excluded_seed_accounts.append(item)
                continue
            if not matches_keywords(item, include_keywords):
                keyword_filtered += 1
                continue
            rows.append(item)
    rows.sort(key=row_sort_key, reverse=True)
    selected_rows, capped_rows, _overflow_rows = apply_account_cap(rows, limit, max_per_account)
    return (
        selected_rows,
        excluded_seed_urls,
        excluded_seed_accounts,
        keyword_filtered,
        len(capped_rows),
        live_candidate_count,
    )


def collect_outperformers(
    trend_report: Path,
    competitors_dir: Path,
    limit: int,
    seed_urls: set[str],
    seed_accounts: set[str],
    exclude_seed_accounts: bool,
    max_per_account: int,
    include_keywords: list[str],
) -> tuple[str, list[dict], dict]:
    (
        live_rows,
        excluded_seed_rows,
        excluded_seed_account_rows,
        keyword_filtered,
        account_capped_count,
        live_candidate_count,
    ) = parse_ranked_tables(
        competitors_dir,
        limit,
        seed_urls,
        seed_accounts,
        exclude_seed_accounts,
        max_per_account,
        include_keywords,
    )
    stats = {
        "excluded_seed_rows": excluded_seed_rows,
        "excluded_seed_account_rows": excluded_seed_account_rows,
        "keyword_filtered_count": keyword_filtered,
        "account_capped_count": account_capped_count,
        "live_candidate_count": live_candidate_count,
    }
    if live_rows:
        return "live_ranked_posts", live_rows, stats
    if live_candidate_count:
        return "no_eligible_live_posts", [], stats

    markdown = read_text(trend_report)
    patterns = parse_numbered_items(markdown_section(markdown, "Target Patterns To Mine"))
    hooks = parse_bullet_items(markdown_section(markdown, "Transferable Hook Formulas"))

    seed_items: list[dict] = []
    for item in patterns:
        seed_items.append({
            "type": "seed_pattern",
            "title": item["title"],
            "why": item["why"] or "Seeded from the local Blob niche strategy.",
            "source": rel(trend_report),
        })
    for hook in hooks:
        seed_items.append({
            "type": "seed_hook_formula",
            "title": hook,
            "why": "Hook formula to test in the productivity / screen-time niche.",
            "source": rel(trend_report),
        })
    return "seed_patterns", seed_items[:limit], stats


def group_outperformers_by_format(outperformers: list[dict]) -> dict[str, list[dict]]:
    grouped = {"videos": [], "carousels": [], "unknown": []}
    for item in outperformers:
        if item.get("type") != "live_ranked_post":
            continue
        grouped[format_bucket(item.get("post_format", "unknown"))].append(item)
    return grouped


def cache_key_for_url(url: str) -> str:
    return hashlib.sha256(canonical_url(url).encode("utf-8")).hexdigest()[:20]


def extension_for_url(url: str, content_type: str | None = None) -> str:
    if content_type:
        guess = mimetypes.guess_extension(content_type.split(";", 1)[0].strip())
        if guess:
            return ".jpg" if guess == ".jpe" else guess
    suffix = Path(urlsplit(url).path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
        return suffix
    return ".jpg"


def best_thumbnail_url(info: dict) -> str | None:
    direct = info.get("thumbnail")
    if direct:
        return direct
    thumbnails = info.get("thumbnails") or []
    if not isinstance(thumbnails, list):
        return None
    candidates = [
        item for item in thumbnails
        if isinstance(item, dict) and item.get("url")
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item.get("height") or 0, item.get("width") or 0), reverse=True)
    return candidates[0]["url"]


def fetch_cached_thumbnail(url: str, cache_dir: Path) -> dict:
    key = cache_key_for_url(url)
    existing = sorted(cache_dir.glob(f"{key}.*"))
    existing = [path for path in existing if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}]
    if existing:
        return {"ok": True, "path": existing[0], "cached": True}

    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        return {"ok": False, "error": f"yt-dlp unavailable: {exc}"}

    try:
        with YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
            info = ydl.extract_info(url, download=False)
        thumbnail_url = best_thumbnail_url(info)
        if not thumbnail_url:
            return {"ok": False, "error": "No thumbnail URL in metadata."}
        request = urllib.request.Request(
            thumbnail_url,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            blob = response.read()
            ext = extension_for_url(thumbnail_url, response.headers.get("Content-Type"))
        out_path = cache_dir / f"{key}{ext}"
        out_path.write_bytes(blob)
        return {
            "ok": True,
            "path": out_path,
            "thumbnail_source_url": thumbnail_url,
            "cached": False,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def attach_thumbnails(outperformers: list[dict], cache_dir: Path, jobs: int) -> dict:
    live_items = [
        item for item in outperformers
        if is_live_item(item) and item.get("url")
    ]
    if not live_items:
        return {"attempted": 0, "cached_or_fetched": 0, "failed": 0}

    cache_dir.mkdir(parents=True, exist_ok=True)
    summary = {"attempted": len(live_items), "cached_or_fetched": 0, "failed": 0}
    max_workers = max(1, min(jobs, len(live_items)))
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(fetch_cached_thumbnail, item["url"], cache_dir): item
            for item in live_items
        }
        for future in as_completed(futures):
            item = futures[future]
            result = future.result()
            if result.get("ok") and result.get("path"):
                path = result["path"]
                item["thumbnail"] = rel(path)
                item["thumbnail_abs"] = str(path)
                item["thumbnail_cached"] = result.get("cached", False)
                if result.get("thumbnail_source_url"):
                    item["thumbnail_source_url"] = result["thumbnail_source_url"]
                summary["cached_or_fetched"] += 1
            else:
                item["thumbnail_error"] = result.get("error", "Unknown thumbnail fetch error.")
                summary["failed"] += 1
    return summary


def first_caption_line(path: Path) -> str:
    text = read_text(path).strip()
    if not text:
        return ""
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:180]
    return ""


def collect_packs(run_manifest: dict, limit: int) -> list[dict]:
    rendered = ((run_manifest.get("render") or {}).get("rendered") or [])[:limit]
    packs: list[dict] = []
    for idx, item in enumerate(rendered, start=1):
        output_dir = REPO_ROOT / item["output_dir"]
        preview = REPO_ROOT / item["preview"]
        caption = REPO_ROOT / item["caption"]
        prompts = REPO_ROOT / item["image_prompts"]
        slides_zip = REPO_ROOT / item["slides_zip"] if item.get("slides_zip") else output_dir / "slides.zip"
        packs.append({
            "rank": idx,
            "title": item.get("title") or output_dir.name,
            "output_dir": rel(output_dir),
            "output_dir_abs": str(output_dir),
            "preview": rel(preview),
            "preview_abs": str(preview),
            "caption": rel(caption),
            "image_prompts": rel(prompts),
            "slides_zip": rel(slides_zip),
            "slides": item.get("slides", []),
            "caption_preview": first_caption_line(caption),
        })
    return packs


def markdown_link(label: str, path: str | None) -> str:
    if not path:
        return label
    return f"[{label}]({path})"


def href_from(base_dir: Path, target: Path | str | None) -> str:
    if not target:
        return "#"
    value = str(target)
    if value.startswith(("http://", "https://")):
        return value
    path = Path(value)
    if not path.is_absolute():
        path = REPO_ROOT / path
    return quote(os.path.relpath(path, base_dir), safe="/._-#")


def escape(value) -> str:
    return html.escape("" if value is None else str(value))


def is_live_item(item: dict) -> bool:
    return item.get("type") == "live_ranked_post"


def live_item_title(item: dict) -> str:
    return item.get("hook") or f"Ranked {format_label(item.get('post_format')).lower()}"


def extend_live_item_markdown(lines: list[str], idx: int, item: dict) -> None:
    lines.extend([
        f"### {idx}. {live_item_title(item)}",
        f"- **Account**: @{item.get('account') or 'unknown'}",
        f"- **Format**: {format_label(item.get('post_format'))}",
        f"- **Thumbnail**: `{item.get('thumbnail_abs') or item.get('thumbnail') or item.get('thumbnail_error', '')}`",
        f"- **URL**: {item.get('url', '')}",
        f"- **Views**: {item.get('views', '')}",
        f"- **Engagement**: {item.get('engagement', '')}",
        f"- **Freshness**: {item.get('freshness', '')}",
        f"- **Attribution**: {item.get('attribution', '')}",
        f"- **Hook/caption**: {item.get('hook', '')}",
        f"- **Source**: `{item.get('source', '')}`",
        "",
    ])


def write_digest_markdown(path: Path, digest: dict) -> None:
    lines = [
        f"# {digest['brand_name']} Local Digest - {digest['run_date']}",
        "",
        f"- **Primary category**: {digest['primary_category']}",
        f"- **Generated at**: {digest['generated_at']}",
        f"- **Signal mode**: {digest['outperformer_mode']}",
        f"- **Seed URLs excluded**: {len(digest.get('excluded_seed_rows', []))}",
        f"- **Seed account rows excluded**: {len(digest.get('excluded_seed_account_rows', []))}",
        f"- **Max per account**: {digest.get('max_per_account')}",
        f"- **Account-capped rows**: {digest.get('account_capped_count', 0)}",
        f"- **Off-niche rows filtered**: {digest.get('keyword_filtered_count', 0)}",
        f"- **Thumbnails cached/fetched**: {(digest.get('thumbnail_summary') or {}).get('cached_or_fetched', 0)}",
        f"- **Review dashboard**: `{digest['review_page_abs']}`",
        "",
    ]

    if digest["outperformer_mode"] in {"live_ranked_posts", "no_eligible_live_posts"}:
        grouped = digest["outperformers_by_format"]
        sections = [
            ("Video Outperformers", grouped.get("videos") or [], "No non-seed video outperformers found in this run."),
            ("Carousel Outperformers", grouped.get("carousels") or [], "No non-seed carousel/photo outperformers found in this run."),
            ("Unknown-Format Outperformers", grouped.get("unknown") or [], "No unknown-format live outperformers found in this run."),
        ]
        for heading, items, empty in sections:
            lines.extend([f"## {heading}", ""])
            if items:
                for idx, item in enumerate(items, start=1):
                    extend_live_item_markdown(lines, idx, item)
            else:
                lines.extend([empty, ""])
        if digest["outperformer_mode"] == "no_eligible_live_posts":
            lines.extend([
                "The collection did find live ranked rows, but none survived seed-account exclusion, niche filtering, and account diversity limits.",
                "",
            ])
    else:
        lines.extend([
            "## Seed Signals",
            "",
        ])
        if digest["outperformers"]:
            for idx, item in enumerate(digest["outperformers"], start=1):
                lines.extend([
                    f"### {idx}. {item['title']}",
                    f"- **Why it matters**: {item.get('why', '')}",
                    f"- **Source**: `{item.get('source', '')}`",
                    "",
                ])
        else:
            lines.extend([
                "No live outperformers or seed patterns found.",
                "",
            ])

    if digest.get("excluded_seed_rows"):
        lines.extend([
            "## Seed Posts Excluded",
            "",
            "These were used as examples for what to look for, not counted as outperformers.",
            "",
        ])
        for idx, item in enumerate(digest["excluded_seed_rows"], start=1):
            lines.extend([
                f"{idx}. {item.get('url', '')}",
                f"   - Account: @{item.get('account') or 'unknown'}",
                f"   - Format: {format_label(item.get('post_format'))}",
                f"   - Source: `{item.get('source', '')}`",
            ])
        lines.append("")

    if digest.get("excluded_seed_account_rows"):
        lines.extend([
            "## Seed Account Rows Excluded",
            "",
            "These came from the same creator accounts as the seed examples. They are useful for pattern study, but not counted as fresh outperformers.",
            "",
        ])
        for idx, item in enumerate(digest["excluded_seed_account_rows"], start=1):
            lines.extend([
                f"{idx}. @{item.get('account') or 'unknown'} - {item.get('url', '')}",
                f"   - Format: {format_label(item.get('post_format'))}",
                f"   - Source: `{item.get('source', '')}`",
            ])
        lines.append("")

    lines.extend([
        "## Post-Ready Packs",
        "",
    ])
    for pack in digest["packs"]:
        lines.extend([
            f"### {pack['rank']}. {pack['title']}",
            f"- **Preview**: `{pack['preview_abs']}`",
            f"- **Folder**: `{pack['output_dir_abs']}`",
            f"- **Caption**: `{pack['caption']}`",
            f"- **Image prompts**: `{pack['image_prompts']}`",
            f"- **Slides ZIP**: `{pack.get('slides_zip', '')}`",
            f"- **Caption preview**: {pack['caption_preview']}",
            "",
        ])

    lines.extend([
        "## Next Local Refinement Prompts",
        "",
        "- `Rerender pack 2 with more premium/stroked TikTok text and no sticker backgrounds.`",
        "- `Make three sharper hook variants for the highest-potential pack.`",
        "- `Swap the background images on pack 3 for more screen-time specific imagery.`",
        "- `Turn signal 1 into five new carousel concepts.`",
        "",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")


def slack_payload(digest: dict) -> dict:
    top_signals = [item for item in digest["outperformers"] if is_live_item(item)][:5]
    if not top_signals:
        top_signals = digest["outperformers"][:5]
    top_packs = digest["packs"][:5]
    signal_lines = []
    for idx, item in enumerate(top_signals, start=1):
        title = item.get("title") or item.get("hook") or item.get("url") or "Signal"
        if is_live_item(item) and item.get("url"):
            account = f"@{item.get('account')}: " if item.get("account") else ""
            signal_lines.append(f"{idx}. <{item['url']}|{account}{format_label(item.get('post_format'))}: {title}>")
        else:
            signal_lines.append(f"{idx}. {title}")
    pack_lines = []
    for pack in top_packs:
        pack_lines.append(f"{pack['rank']}. {pack['title']} - {pack['preview_abs']}")
    return {
        "text": f"{digest['brand_name']} local digest ready: {len(top_signals)} eligible signals, {len(top_packs)} post-ready packs.",
        "blocks": [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*{digest['brand_name']} local digest ready*\nPrimary category: {digest['primary_category']}",
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*Outperformers / signals*\n" + ("\n".join(signal_lines) or "None found after excluding seed posts/accounts and applying account diversity caps."),
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": "*Post-ready packs*\n" + ("\n".join(pack_lines) or "None found."),
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"Review locally: `{digest['review_page_abs']}`",
                },
            },
        ],
    }


def render_live_signal_card(base_dir: Path, item: dict, idx: int) -> str:
    title = live_item_title(item)
    source_link = (
        f'<a class="button primary" href="{escape(item.get("url"))}">Open source post</a>'
        if item.get("url") else
        '<span class="button disabled">No source URL</span>'
    )
    thumbnail = item.get("thumbnail")
    thumb_html = (
        f"""
        <a class="source-thumb" href="{escape(item.get("url"))}">
          <img src="{href_from(base_dir, thumbnail)}" alt="{escape(title)} source thumbnail">
        </a>
        """
        if thumbnail else
        ""
    )
    meta = [
        ("Account", f"@{item.get('account')}" if item.get("account") else "unknown"),
        ("Format", format_label(item.get("post_format"))),
        ("Views", item.get("views")),
        ("Engagement", item.get("engagement")),
        ("Freshness", item.get("freshness")),
        ("Attribution", item.get("attribution")),
    ]
    meta_html = "".join(
        f'<span><strong>{escape(label)}</strong>{escape(value or "unknown")}</span>'
        for label, value in meta
    )
    return f"""
    <article class="signal">
      {thumb_html}
      <div class="rank">#{idx}</div>
      <div>
        <p class="eyebrow">Live ranked {escape(format_label(item.get("post_format")).lower())}</p>
        <h3>{escape(title)}</h3>
        <div class="metric-grid">{meta_html}</div>
        <div class="actions">
          {source_link}
          <a class="button" href="{href_from(base_dir, item.get("source"))}">source notes</a>
        </div>
      </div>
    </article>
    """


def render_seed_signal_card(base_dir: Path, item: dict, idx: int) -> str:
    return f"""
    <article class="signal">
      <div class="rank">#{idx}</div>
      <div>
        <p class="eyebrow">Seed signal</p>
        <h3>{escape(item.get("title"))}</h3>
        <p>{escape(item.get("why"))}</p>
        <div class="actions">
          <a class="button" href="{href_from(base_dir, item.get("source"))}">source report</a>
        </div>
      </div>
    </article>
    """


def render_empty_card(message: str) -> str:
    return f"""
    <article class="signal empty">
      <div class="rank">0</div>
      <div>
        <p class="eyebrow">No matches</p>
        <h3>{escape(message)}</h3>
      </div>
    </article>
    """


def render_signal_sections(base_dir: Path, digest: dict) -> str:
    if digest["outperformer_mode"] in {"live_ranked_posts", "no_eligible_live_posts"}:
        grouped = digest["outperformers_by_format"]
        empty_suffix = (
            " after excluding seed accounts and applying diversity caps."
            if digest["outperformer_mode"] == "no_eligible_live_posts" else "."
        )
        sections = [
            ("Video Outperformers", grouped.get("videos") or [], f"No non-seed video outperformers found{empty_suffix}"),
            ("Carousel Outperformers", grouped.get("carousels") or [], f"No non-seed carousel/photo outperformers found{empty_suffix}"),
            ("Unknown Format", grouped.get("unknown") or [], f"No unknown-format live outperformers found{empty_suffix}"),
        ]
        html_sections = []
        for title, items, empty in sections:
            cards = [
                render_live_signal_card(base_dir, item, idx)
                for idx, item in enumerate(items, start=1)
            ] or [render_empty_card(empty)]
            html_sections.append(f"""
            <section class="subsection">
              <h3>{escape(title)}</h3>
              <div class="signals">{''.join(cards)}</div>
            </section>
            """)
        return "".join(html_sections)

    cards = [
        render_seed_signal_card(base_dir, item, idx)
        for idx, item in enumerate(digest["outperformers"], start=1)
    ] or [render_empty_card("No seed signals found.")]
    return f'<div class="signals">{"".join(cards)}</div>'


def write_digest_html(path: Path, digest: dict) -> None:
    base_dir = path.parent
    live_count = sum(1 for item in digest["outperformers"] if is_live_item(item) and item.get("url"))
    seed_exclusion_count = len(digest.get("excluded_seed_rows", []))
    seed_account_exclusion_count = len(digest.get("excluded_seed_account_rows", []))
    keyword_filtered_count = digest.get("keyword_filtered_count", 0)
    account_capped_count = digest.get("account_capped_count", 0)
    thumbnail_summary = digest.get("thumbnail_summary") or {}
    signal_sections = render_signal_sections(base_dir, digest)

    pack_cards = []
    for pack in digest["packs"]:
        pack_cards.append(f"""
        <article class="pack">
          <a class="preview" href="{href_from(base_dir, pack.get("preview"))}">
            <img src="{href_from(base_dir, pack.get("preview"))}" alt="{escape(pack.get("title"))} contact sheet">
          </a>
          <div class="pack-body">
            <p class="eyebrow">Post-ready pack #{escape(pack.get("rank"))}</p>
            <h3>{escape(pack.get("title"))}</h3>
            <p>{escape(pack.get("caption_preview"))}</p>
            <div class="actions">
              <a class="button primary" href="{href_from(base_dir, pack.get("output_dir"))}">deck folder</a>
              <a class="button" href="{href_from(base_dir, pack.get("slides_zip"))}">download slides zip</a>
              <a class="button" href="{href_from(base_dir, pack.get("caption"))}">caption</a>
              <a class="button" href="{href_from(base_dir, pack.get("image_prompts"))}">image prompts</a>
            </div>
          </div>
        </article>
        """)

    live_note = (
        f"{live_count} live ranked source link{'s' if live_count != 1 else ''} included after excluding {seed_exclusion_count} seed URL{'s' if seed_exclusion_count != 1 else ''}, {seed_account_exclusion_count} seed-account row{'s' if seed_account_exclusion_count != 1 else ''}, and applying a max of {digest.get('max_per_account')} per account."
        if live_count else
        f"No eligible non-seed live outperformers found in this run. Excluded {seed_exclusion_count} exact seed URL{'s' if seed_exclusion_count != 1 else ''} and {seed_account_exclusion_count} row{'s' if seed_account_exclusion_count != 1 else ''} from seed accounts. This means the current collection has not mined enough beyond the seed creators yet."
    )
    batch_slides_zip = digest.get("batch_slides_zip")
    batch_slides_zip_html = (
        f'<a class="button primary" href="{href_from(base_dir, batch_slides_zip)}">download all slides</a>'
        if batch_slides_zip else
        ""
    )
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(digest['brand_name'])} Digest - {escape(digest['run_date'])}</title>
  <style>
    :root {{
      color-scheme: light;
      --bg: #f5f2ec;
      --panel: #fffdfa;
      --ink: #161514;
      --muted: #635f58;
      --line: #ded7cb;
      --accent: #1d3b34;
      --accent-soft: #e5eee7;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
      background: var(--bg);
      color: var(--ink);
    }}
    header {{
      background: var(--panel);
      border-bottom: 1px solid var(--line);
      padding: 34px 38px 24px;
    }}
    h1 {{ margin: 0 0 10px; font-size: 34px; letter-spacing: 0; }}
    h2 {{ margin: 0 0 14px; font-size: 24px; }}
    h3 {{ margin: 2px 0 8px; font-size: 20px; line-height: 1.15; }}
    p {{ line-height: 1.45; color: var(--muted); }}
    main {{ padding: 28px 38px 46px; }}
    .summary, .signal, .pack {{
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
    }}
    .summary {{ padding: 18px; margin-bottom: 22px; }}
    .summary-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 12px;
      margin-top: 14px;
    }}
    .summary-grid span, .metric-grid span {{
      display: block;
      background: #f4f0e8;
      border-radius: 6px;
      padding: 10px 12px;
      color: var(--muted);
    }}
    strong {{ display: block; color: var(--ink); margin-bottom: 3px; }}
    .section {{ margin-top: 28px; }}
    .subsection {{ margin-top: 18px; }}
    .subsection h3 {{ margin-bottom: 10px; }}
    .signals {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(330px, 1fr));
      gap: 14px;
    }}
    .signal {{
      display: grid;
      grid-template-columns: 54px 1fr;
      gap: 14px;
      padding: 16px;
    }}
    .signal.empty {{ opacity: 0.75; }}
    .source-thumb {{
      grid-column: 1 / -1;
      display: block;
      aspect-ratio: 9 / 16;
      max-height: 520px;
      overflow: hidden;
      border-radius: 8px;
      background: #eee;
      border: 1px solid var(--line);
    }}
    .source-thumb img {{
      display: block;
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center;
    }}
    .rank {{
      width: 44px;
      height: 44px;
      border-radius: 999px;
      display: grid;
      place-items: center;
      background: var(--accent-soft);
      color: var(--accent);
      font-weight: 800;
      font-size: 14px;
    }}
    .eyebrow {{
      margin: 0;
      text-transform: uppercase;
      letter-spacing: 0;
      font-size: 12px;
      font-weight: 800;
      color: var(--accent);
    }}
    .metric-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
      gap: 8px;
      margin: 12px 0;
    }}
    .packs {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
      gap: 18px;
    }}
    .pack {{ overflow: hidden; }}
    .preview img {{ display: block; width: 100%; background: #eee; }}
    .pack-body {{ padding: 16px; }}
    .actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 12px;
    }}
    .button {{
      display: inline-flex;
      align-items: center;
      min-height: 34px;
      border: 1px solid var(--line);
      border-radius: 999px;
      padding: 7px 11px;
      color: var(--ink);
      background: #fff;
      text-decoration: none;
      font-size: 14px;
      font-weight: 700;
    }}
    .button.primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
    .button.disabled {{ color: #918a7e; background: #f2ede5; }}
    .note {{
      border-left: 4px solid var(--accent);
      background: #fffdfa;
      padding: 12px 14px;
      margin: 0 0 16px;
      border-radius: 6px;
    }}
  </style>
</head>
<body>
  <header>
    <h1>{escape(digest['brand_name'])} Local Digest</h1>
    <p>{escape(digest['primary_category'])}</p>
  </header>
  <main>
    <section class="summary">
      <h2>Run Summary</h2>
      <p class="note">{escape(live_note)}</p>
      <div class="summary-grid">
        <span><strong>Date</strong>{escape(digest['run_date'])}</span>
        <span><strong>Signal mode</strong>{escape(digest['outperformer_mode'])}</span>
        <span><strong>Signals</strong>{len(digest['outperformers'])}</span>
        <span><strong>Seed URLs excluded</strong>{seed_exclusion_count}</span>
        <span><strong>Seed account rows excluded</strong>{seed_account_exclusion_count}</span>
        <span><strong>Max per account</strong>{escape(digest.get('max_per_account'))}</span>
        <span><strong>Account-capped rows</strong>{account_capped_count}</span>
        <span><strong>Off-niche filtered</strong>{keyword_filtered_count}</span>
        <span><strong>Thumbnails</strong>{escape(thumbnail_summary.get('cached_or_fetched', 0))}/{escape(thumbnail_summary.get('attempted', 0))}</span>
        <span><strong>Packs</strong>{len(digest['packs'])}</span>
      </div>
      <div class="actions">
        <a class="button primary" href="{href_from(base_dir, digest.get('review_page'))}">review dashboard</a>
        {batch_slides_zip_html}
        <a class="button" href="{href_from(base_dir, digest.get('trend_report'))}">trend report</a>
        <a class="button" href="{href_from(base_dir, digest.get('collection_status'))}">collection status</a>
      </div>
    </section>
    <section class="section">
      <h2>Outperformers / Signals</h2>
      {signal_sections}
    </section>
    <section class="section">
      <h2>Post-Ready Packs</h2>
      <div class="packs">{''.join(pack_cards)}</div>
    </section>
  </main>
</body>
</html>
"""
    path.write_text(page, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Write a local Blob digest for signals and post-ready packs.")
    parser.add_argument("--run-manifest", default=str(DEFAULT_READY_LATEST / "latest-run.json"))
    parser.add_argument("--trend-report", help="Trend report markdown. Defaults to trends/<run date>.md.")
    parser.add_argument("--collection-status", help="Collection status markdown. Defaults to trends/<run date>-collection-status.md.")
    parser.add_argument("--competitors-dir", default=str(DEFAULT_TRENDWATCH / "competitors"))
    parser.add_argument("--out-dir", default=str(DEFAULT_READY_LATEST))
    parser.add_argument("--brand-name", default="Blob")
    parser.add_argument("--primary-category", default="productivity / screen time / self-improvement")
    parser.add_argument(
        "--seed-url-file",
        action="append",
        default=[],
        help="URL file whose posts are examples to exclude from outperformer rankings. Repeatable.",
    )
    parser.add_argument(
        "--include-keyword",
        action="append",
        default=[],
        help="Only keep live ranked rows whose caption/source/url contains this keyword. Repeatable or comma-separated.",
    )
    parser.add_argument(
        "--fetch-thumbnails",
        action="store_true",
        help="Fetch and cache poster thumbnails for final live outperformers.",
    )
    parser.add_argument(
        "--include-seed-accounts",
        action="store_true",
        help="Allow rows from accounts found in --seed-url-file. Default excludes those accounts.",
    )
    parser.add_argument(
        "--max-per-account",
        type=int,
        default=2,
        help="Maximum eligible live outperformers to show from one account. Use 0 to disable.",
    )
    parser.add_argument(
        "--thumbnail-cache-dir",
        help="Where to cache source thumbnails. Defaults to <out-dir>/live-thumbnails.",
    )
    parser.add_argument("--thumbnail-jobs", type=int, default=6)
    parser.add_argument("--top-outperformers", type=int, default=8)
    parser.add_argument("--top-packs", type=int, default=5)
    args = parser.parse_args()
    c.set_tool("blob_digest")

    run_manifest_path = resolve_repo_path(args.run_manifest)
    assert run_manifest_path
    run_manifest = read_json(run_manifest_path)
    run_date = run_manifest.get("date") or datetime.now(timezone.utc).date().isoformat()

    trend_report = resolve_repo_path(
        args.trend_report,
        DEFAULT_TRENDWATCH / "trends" / f"{run_date}.md",
    )
    collection_status = resolve_repo_path(
        args.collection_status,
        DEFAULT_TRENDWATCH / "trends" / f"{run_date}-collection-status.md",
    )
    competitors_dir = resolve_repo_path(args.competitors_dir, DEFAULT_TRENDWATCH / "competitors")
    out_dir = resolve_repo_path(args.out_dir, DEFAULT_READY_LATEST)
    assert trend_report and collection_status and competitors_dir and out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    seed_url_files = [
        resolve_repo_path(path)
        for path in args.seed_url_file
    ]
    seed_url_files = [path for path in seed_url_files if path is not None]
    seed_urls, seed_accounts = load_seed_context(seed_url_files)
    include_keywords = normalize_keywords(args.include_keyword)

    mode, outperformers, outperformer_stats = collect_outperformers(
        trend_report,
        competitors_dir,
        args.top_outperformers,
        seed_urls,
        seed_accounts,
        not args.include_seed_accounts,
        args.max_per_account,
        include_keywords,
    )
    packs = collect_packs(run_manifest, args.top_packs)
    review_page = REPO_ROOT / (run_manifest.get("review_dir") or rel(DEFAULT_READY_LATEST)) / "index.html"
    thumbnail_cache_dir = resolve_repo_path(args.thumbnail_cache_dir, out_dir / "live-thumbnails")
    thumbnail_summary = {"attempted": 0, "cached_or_fetched": 0, "failed": 0}
    if args.fetch_thumbnails:
        assert thumbnail_cache_dir is not None
        thumbnail_summary = attach_thumbnails(outperformers, thumbnail_cache_dir, args.thumbnail_jobs)
    grouped = group_outperformers_by_format(outperformers)
    digest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_date": run_date,
        "brand_name": args.brand_name,
        "primary_category": args.primary_category,
        "outperformer_mode": mode,
        "seed_url_files": [rel(path) for path in seed_url_files],
        "seed_url_count": len(seed_urls),
        "seed_accounts": sorted(seed_accounts),
        "exclude_seed_accounts": not args.include_seed_accounts,
        "max_per_account": args.max_per_account,
        "excluded_seed_rows": outperformer_stats["excluded_seed_rows"],
        "excluded_seed_account_rows": outperformer_stats["excluded_seed_account_rows"],
        "include_keywords": include_keywords,
        "keyword_filtered_count": outperformer_stats["keyword_filtered_count"],
        "account_capped_count": outperformer_stats["account_capped_count"],
        "live_candidate_count": outperformer_stats["live_candidate_count"],
        "thumbnail_cache_dir": rel(thumbnail_cache_dir),
        "thumbnail_summary": thumbnail_summary,
        "run_manifest": rel(run_manifest_path),
        "batch_slides_zip": (run_manifest.get("render") or {}).get("batch_slides_zip") or run_manifest.get("batch_slides_zip"),
        "trend_report": rel(trend_report),
        "collection_status": rel(collection_status),
        "review_page": rel(review_page),
        "review_page_abs": str(review_page),
        "outperformers": outperformers,
        "outperformers_by_format": grouped,
        "packs": packs,
    }

    markdown_path = out_dir / "digest.md"
    html_path = out_dir / "digest.html"
    json_path = out_dir / "digest.json"
    slack_path = out_dir / "slack-payload.json"
    write_digest_markdown(markdown_path, digest)
    write_digest_html(html_path, digest)
    json_path.write_text(json.dumps(digest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    slack_path.write_text(json.dumps(slack_payload(digest), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    c.emit({
        "run_date": run_date,
        "brand_name": args.brand_name,
        "primary_category": args.primary_category,
        "outperformer_mode": mode,
        "outperformers_count": len(outperformers),
        "video_outperformers_count": len(grouped["videos"]),
        "carousel_outperformers_count": len(grouped["carousels"]),
        "seed_urls_excluded_count": len(outperformer_stats["excluded_seed_rows"]),
        "seed_account_rows_excluded_count": len(outperformer_stats["excluded_seed_account_rows"]),
        "keyword_filtered_count": outperformer_stats["keyword_filtered_count"],
        "account_capped_count": outperformer_stats["account_capped_count"],
        "live_candidate_count": outperformer_stats["live_candidate_count"],
        "thumbnail_summary": thumbnail_summary,
        "packs_count": len(packs),
        "digest_markdown": rel(markdown_path),
        "digest_html": rel(html_path),
        "digest_json": rel(json_path),
        "slack_payload": rel(slack_path),
        "review_page": rel(review_page),
    })


if __name__ == "__main__":
    main()
