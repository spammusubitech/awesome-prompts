#!/usr/bin/env python3
"""blob_manual_pack - turn approved manual carousel copy into rendered packs.

This is the human-gated Blob workflow:

  examples/direct text -> Codex copy draft -> user edits/approves Markdown
  -> JSON specs -> rendered TikTok carousel slides -> review page

It intentionally does not invent copy. The input Markdown is the source of truth.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote

import _common as c
import content_manifest as cm


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ACCOUNT_ROOT = REPO_ROOT / "workspace" / "accounts" / "blob"
DEFAULT_CAROUSELS_ROOT = DEFAULT_ACCOUNT_ROOT / "production" / "carousels"
DEFAULT_READY_ROOT = DEFAULT_ACCOUNT_ROOT / "production" / "ready"
DEFAULT_HOOK_BANK = DEFAULT_ACCOUNT_ROOT / "production" / "photo-banks" / "hooks" / "face-visible"
DEFAULT_IMAGE_BANK = DEFAULT_ACCOUNT_ROOT / "production" / "photo-banks" / "adhd-scenery"
EXERCISE_HOOK_BANK = DEFAULT_ACCOUNT_ROOT / "production" / "photo-banks" / "exercise" / "hooks"
EXERCISE_IMAGE_BANK = DEFAULT_ACCOUNT_ROOT / "production" / "photo-banks" / "exercise" / "body" / "faceless"
CODEX_PYTHON = Path.home() / ".cache" / "codex-runtimes" / "codex-primary-runtime" / "dependencies" / "python" / "bin" / "python3"

DECK_HEADING = re.compile(r"^##\s+(?:Carousel|Deck)\s*:\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)
SLIDE_HEADING = re.compile(r"^###[ \t]+Slide[ \t]+(\d+)[ \t]*(?:[-\u2013\u2014][ \t]*(.+?))?[ \t]*$", re.MULTILINE | re.IGNORECASE)
CAPTION_HEADING = re.compile(r"^###\s+Caption\s*$", re.MULTILINE | re.IGNORECASE)
FIELD_RE = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?([A-Za-z][A-Za-z0-9 _/-]*?)(?:\*\*)?\s*:\s*(.*)$")
KNOWN_FIELD_KEYS = {
    "body",
    "body_image_offset",
    "background_image_path",
    "blob_plug",
    "caption",
    "copy_status",
    "content_id",
    "cover_text",
    "design_notes",
    "final_cta",
    "format",
    "avoid_boxes",
    "avoid_regions",
    "face_box",
    "face_boxes",
    "founder_angle",
    "headline",
    "hook",
    "hook_image_offset",
    "experiment_id",
    "image",
    "image_path",
    "image_rule",
    "image_treatment",
    "notes",
    "noodle_plug",
    "platforms",
    "parent_content_id",
    "phone_rotation",
    "phone_scale",
    "phone_offset_y",
    "reference",
    "reference_trend_or_source",
    "setting",
    "source",
    "source_urls",
    "status",
    "subject_box",
    "subject_boxes",
    "target_theme",
    "text",
    "text_placement",
    "text_position",
    "title",
    "visual",
    "visual_direction",
    "variant_axis",
    "waddle_plug",
}
SLIDE_PLACEMENT_KEYS = (
    "avoid_boxes",
    "avoid_regions",
    "background_image_path",
    "face_box",
    "face_boxes",
    "image_treatment",
    "phone_rotation",
    "phone_scale",
    "phone_offset_y",
    "subject_box",
    "subject_boxes",
    "text_placement",
    "text_position",
)


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def resolve_repo_path(value: str | None, default: Path | None = None) -> Path | None:
    if value is None:
        return default
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


def campaign_default_banks(campaign_slug: str, hook_bank: str, image_bank: str) -> tuple[str, str]:
    if not re.search(r"\b(run|runner|running|exercise|workout|fitness)\b", campaign_slug):
        return hook_bank, image_bank
    if hook_bank == rel(DEFAULT_HOOK_BANK):
        hook_bank = rel(EXERCISE_HOOK_BANK)
    if image_bank == rel(DEFAULT_IMAGE_BANK):
        image_bank = rel(EXERCISE_IMAGE_BANK)
    return hook_bank, image_bank


def slugify(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = value.strip("-")
    return value[:82] or "manual-carousel"


def normalize_key(key: str) -> str:
    key = key.strip().lower()
    key = re.sub(r"[^a-z0-9]+", "_", key)
    return key.strip("_")


def parse_int(value: str | None, default: int = 0) -> int:
    if not value:
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def parse_fields(block: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    current: str | None = None
    for raw_line in block.splitlines():
        line = raw_line.rstrip()
        match = FIELD_RE.match(line)
        if match:
            candidate = normalize_key(match.group(1))
            if candidate in KNOWN_FIELD_KEYS:
                current = candidate
                fields[current] = match.group(2).strip()
                continue
            if current:
                fields[current] = (fields[current] + "\n" + line.strip()).strip()
            continue
        stripped = line.strip()
        if current and stripped and not stripped.startswith("#"):
            fields[current] = (fields[current] + "\n" + stripped).strip()
    return fields


def section_ranges(pattern: re.Pattern[str], text: str) -> list[tuple[re.Match[str], int, int]]:
    matches = list(pattern.finditer(text))
    ranges = []
    for idx, match in enumerate(matches):
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        ranges.append((match, start, end))
    return ranges


def first_value(fields: dict[str, str], keys: list[str], default: str = "") -> str:
    for key in keys:
        value = fields.get(key)
        if value:
            return value.strip()
    return default


def split_platforms(value: str) -> list[str]:
    if not value:
        return ["TikTok carousel", "Instagram carousel/Reels"]
    return [part.strip() for part in re.split(r"[,/]+", value) if part.strip()]


def carry_slide_placement_fields(slide: dict, fields: dict[str, str]) -> dict:
    for key in SLIDE_PLACEMENT_KEYS:
        if fields.get(key):
            slide[key] = fields[key]
    return slide


def role_for(slide_num: int, role_text: str, max_slide: int) -> str:
    lower = role_text.lower()
    if "cover" in lower or slide_num == 1:
        return "cover"
    if "cta" in lower or "end" in lower or "plug" in lower or slide_num == max_slide:
        return "cta"
    return "body"


def parse_caption(deck_body: str) -> tuple[str, str]:
    match = CAPTION_HEADING.search(deck_body)
    if not match:
        return deck_body, ""
    return deck_body[:match.start()].rstrip(), deck_body[match.end():].strip()


def parse_decks(
    markdown: str,
    copy_file: Path,
    campaign: str,
    account: str = "blob",
) -> list[dict]:
    deck_ranges = section_ranges(DECK_HEADING, markdown)
    if not deck_ranges:
        c.fail("No `## Carousel: ...` sections found in the copy file.", code="bad_input")

    specs: list[dict] = []
    for deck_index, (deck_match, deck_start, deck_end) in enumerate(deck_ranges, start=1):
        title = deck_match.group(1).strip()
        deck_text = markdown[deck_start:deck_end].strip()
        deck_text, caption_block = parse_caption(deck_text)
        slide_ranges = section_ranges(SLIDE_HEADING, deck_text)
        if not slide_ranges:
            c.fail(f"No `### Slide N` sections found for deck `{title}`.", code="bad_input")

        first_slide_start = slide_ranges[0][0].start()
        metadata = parse_fields(deck_text[:first_slide_start])
        max_slide = max(int(match.group(1)) for match, _, _ in slide_ranges)
        slides = []

        for slide_match, slide_start, slide_end in slide_ranges:
            slide_num = int(slide_match.group(1))
            role_hint = slide_match.group(2) or ""
            role = role_for(slide_num, role_hint, max_slide)
            fields = parse_fields(deck_text[slide_start:slide_end])
            visual = first_value(fields, ["visual_direction", "visual", "image", "setting"], "Owned vertical lifestyle photo from the selected bank.")
            design_notes = first_value(fields, ["design_notes", "notes"], "TikTok-native text overlay, no background box unless needed for readability.")

            if role == "cover":
                text = first_value(fields, ["text", "cover_text", "hook"], metadata.get("cover_text", title))
                slide = carry_slide_placement_fields({
                    "slide": slide_num,
                    "role": "cover",
                    "text": text,
                    "visual_direction": visual,
                    "design_notes": design_notes,
                }, fields)
            elif role == "cta":
                headline = first_value(fields, ["headline", "title"], "try one tiny speed bump")
                body = first_value(fields, ["body", "text"], metadata.get("final_cta", "Blob Screen Time adds a pause before the apps you keep opening on autopilot."))
                slide = carry_slide_placement_fields({
                    "slide": slide_num,
                    "role": "cta",
                    "headline": headline,
                    "text": body,
                    "visual_direction": visual,
                    "design_notes": design_notes,
                }, fields)
            else:
                headline = first_value(fields, ["headline", "title"], fields.get("text", ""))
                body = first_value(fields, ["body", "text"], "")
                slide = carry_slide_placement_fields({
                    "slide": slide_num,
                    "role": "body",
                    "headline": headline,
                    "text": body,
                    "visual_direction": visual,
                    "design_notes": design_notes,
                }, fields)

            if fields.get("image_path"):
                slide["image_path"] = fields["image_path"]
            slides.append(slide)

        cover_text = metadata.get("cover_text") or slides[0].get("text") or title
        final_cta = metadata.get("final_cta") or slides[-1].get("text") or "Save this for the next time your phone starts making choices for you."
        caption = caption_block or metadata.get("caption") or f"{cover_text}\n\nSave this for later."

        spec = {
            "schema_version": "1.1",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_idea_file": rel(copy_file),
            "idea_number": deck_index,
            "title": title,
            "target_theme": metadata.get("target_theme", campaign),
            "reference_trend_or_source": first_value(metadata, ["reference_trend_or_source", "reference", "source"], "Manual examples/direct text supplied by user."),
            "format": metadata.get("format", f"{len(slides)}-slide TikTok carousel"),
            "platforms": split_platforms(metadata.get("platforms", "")),
            "cover_text": cover_text,
            "final_cta": final_cta,
            "blob_plug": metadata.get("blob_plug", ""),
            "waddle_plug": metadata.get("waddle_plug", ""),
            "noodle_plug": metadata.get("noodle_plug", ""),
            "product_plug": first_value(metadata, ["noodle_plug", "waddle_plug", "blob_plug"], "Mention the product lightly as a practical support, not as the whole point of the post."),
            "founder_angle": metadata.get("founder_angle", "None"),
            "hook_image_offset": parse_int(metadata.get("hook_image_offset"), deck_index - 1),
            "body_image_offset": parse_int(metadata.get("body_image_offset"), (deck_index - 1) * 3),
            "faceless_image_notes": [
                "Use exactly one face-visible owned/generated photo, and only for slide 1/title.",
                "Choose hook and body banks by topic: exercise carousels use running/gym scenery; focus/routine carousels use desk, bed, cafe, commute, and phone-detail imagery.",
                "Use mostly no-person/no-face scenery, desk, travel, routine, object, or gear photos for body slides.",
                "One or two face-hidden photos may appear after slide 1, but the majority of body slides should remain no-person/no-face.",
                "Do not bake text into source images; all text is composited by the renderer.",
            ],
            "slides": sorted(slides, key=lambda item: item["slide"]),
            "caption": caption,
            "notes": {
                "campaign": campaign,
                "manual_copy": True,
                "copy_status": metadata.get("status", "approved/manual"),
            },
        }
        manual_urls = [
            value.strip()
            for value in re.split(r"[\s,]+", metadata.get("source_urls", ""))
            if value.strip().startswith(("http://", "https://"))
        ]
        spec["source_urls"] = list(dict.fromkeys([*manual_urls, *cm.extract_source_urls(spec)]))
        spec["angle_tags"] = [
            value.strip()
            for value in re.split(r"[,/]+", metadata.get("target_theme", campaign))
            if value.strip()
        ]
        spec["parent_content_id"] = metadata.get("parent_content_id") or None
        spec["variant_axis"] = metadata.get("variant_axis") or None
        generated_content_id, generated_experiment_id = cm.content_identity(spec, account, title)
        spec["content_id"] = metadata.get("content_id") or generated_content_id
        spec["experiment_id"] = metadata.get("experiment_id") or generated_experiment_id
        specs.append(spec)

    return specs


def write_specs(specs: list[dict], spec_dir: Path) -> list[Path]:
    spec_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for idx, spec in enumerate(specs, start=1):
        path = spec_dir / f"{idx}-{slugify(spec['title'])}.json"
        path.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths.append(path)
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(specs),
        "specs": [rel(path) for path in paths],
    }
    (spec_dir / "manual-batch-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return paths


def default_python() -> str:
    return str(CODEX_PYTHON if CODEX_PYTHON.exists() else Path(sys.executable))


def run_enveloped(cmd: list[str]) -> dict:
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    try:
        envelope = json.loads(proc.stdout)
    except json.JSONDecodeError:
        c.fail(
            f"`{' '.join(cmd)}` did not return parseable JSON.",
            code="bad_tool_output",
            stdout=proc.stdout[-1200:],
            stderr=proc.stderr[-1200:],
            exit_code=proc.returncode,
        )
    if not envelope.get("ok"):
        error = envelope.get("error", {})
        c.fail(
            error.get("message", f"`{' '.join(cmd)}` failed."),
            code=error.get("code", "tool_failed"),
            details=error,
            stderr=proc.stderr[-1200:],
            exit_code=proc.returncode,
        )
    return envelope["data"]


def href_from(review_dir: Path, target: Path) -> str:
    return quote(os.path.relpath(target, review_dir), safe="/._-#")


def maybe_link(review_dir: Path, label: str, target: Path) -> str:
    if target.exists():
        return f'<a href="{href_from(review_dir, target)}">{html.escape(label)}</a>'
    return f"<span>{html.escape(label)} missing</span>"


def write_review_page(review_dir: Path, copy_file: Path, spec_dir: Path, render_data: dict, campaign: str) -> Path:
    review_dir.mkdir(parents=True, exist_ok=True)
    cards = []
    for item in render_data.get("rendered", []):
        deck_dir = REPO_ROOT / item["output_dir"]
        preview = REPO_ROOT / item["preview"]
        caption = REPO_ROOT / item["caption"]
        content_manifest = deck_dir / "content-manifest.json"
        slides_zip = REPO_ROOT / item["slides_zip"] if item.get("slides_zip") else deck_dir / "slides.zip"
        slides = []
        for idx, slide in enumerate(item.get("slides", []), start=1):
            slide_path = REPO_ROOT / slide
            slides.append(f'<a href="{href_from(review_dir, slide_path)}">slide {idx:02d}</a>')
        cards.append(f"""
        <article>
          <h2>{html.escape(item.get("title") or deck_dir.name)}</h2>
          <a href="{href_from(review_dir, preview)}"><img src="{href_from(review_dir, preview)}" alt="{html.escape(item.get("title") or "carousel")} contact sheet"></a>
          <div class="links">
            {maybe_link(review_dir, "deck folder", deck_dir)}
            {maybe_link(review_dir, "caption", caption)}
            {maybe_link(review_dir, "content manifest", content_manifest)}
            {maybe_link(review_dir, "download slides zip", slides_zip)}
          </div>
          <div class="slides">{' '.join(slides)}</div>
        </article>
        """)

    batch_zip = REPO_ROOT / render_data["batch_slides_zip"] if render_data.get("batch_slides_zip") else None
    batch_zip_link = maybe_link(review_dir, "download all slides", batch_zip) if batch_zip else "<span>download all slides missing</span>"

    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Blob Manual Pack - {html.escape(campaign)}</title>
  <style>
    body {{
      margin: 0;
      font: 15px/1.45 -apple-system, BlinkMacSystemFont, "SF Pro Text", Helvetica, Arial, sans-serif;
      color: #171717;
      background: #f5f2ec;
    }}
    main {{ width: min(1180px, calc(100% - 40px)); margin: 34px auto 56px; }}
    header {{ display: flex; justify-content: space-between; gap: 24px; align-items: flex-end; margin-bottom: 22px; border-bottom: 1px solid #ddd6cb; padding-bottom: 18px; }}
    h1 {{ margin: 0 0 6px; font-size: 28px; letter-spacing: 0; }}
    h2 {{ margin: 0 0 10px; font-size: 18px; line-height: 1.2; letter-spacing: 0; }}
    p {{ margin: 0; color: #67615a; }}
    .meta {{ text-align: right; white-space: nowrap; color: #67615a; font-size: 13px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(310px, 1fr)); gap: 18px; }}
    article {{ background: #fff; border: 1px solid #ddd6cb; border-radius: 8px; overflow: hidden; box-shadow: 0 1px 12px rgba(0,0,0,.05); }}
    article img {{ width: 100%; display: block; border-bottom: 1px solid #ddd6cb; background: #eee; }}
    article > *:not(a) {{ padding-left: 16px; padding-right: 16px; }}
    article h2 {{ padding-top: 16px; }}
    .links, .slides {{ display: flex; flex-wrap: wrap; gap: 8px; padding-bottom: 16px; }}
    .slides {{ padding-top: 8px; }}
    a {{ color: #171717; text-decoration: none; border: 1px solid #ddd6cb; border-radius: 999px; padding: 7px 10px; background: #fbfaf7; font-size: 13px; }}
    article > a {{ display: block; border: 0; border-radius: 0; padding: 0; background: transparent; }}
  </style>
</head>
<body>
  <main>
    <header>
      <div>
        <h1>Blob Manual Pack</h1>
        <p>Rendered from approved copy, not automated trend discovery. Copy source: {maybe_link(review_dir, rel(copy_file), copy_file)}</p>
      </div>
      <div class="meta">
        <div>{html.escape(campaign)}</div>
        <div>{render_data.get("count", 0)} carousels</div>
        <div>{maybe_link(review_dir, "specs", spec_dir)}</div>
        <div>{batch_zip_link}</div>
      </div>
    </header>
    <section class="grid">
      {''.join(cards)}
    </section>
  </main>
</body>
</html>
"""
    path = review_dir / "index.html"
    path.write_text(page, encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert approved manual Blob carousel copy into specs and optional rendered slides.")
    parser.add_argument("--copy-file", required=True, help="Approved Markdown copy file containing `## Carousel:` sections.")
    parser.add_argument("--campaign", required=True, help="Short campaign slug, e.g. adhd-doomscrolling.")
    parser.add_argument(
        "--account",
        default="blob",
        help="Account slug used for stable content IDs (default: blob).",
    )
    parser.add_argument("--date", default=date.today().isoformat(), help="Date prefix used in default output folders.")
    parser.add_argument("--spec-dir", help="Output directory for generated JSON specs.")
    parser.add_argument("--ready-dir", help="Output directory for rendered slides.")
    parser.add_argument("--hook-bank", default=rel(DEFAULT_HOOK_BANK), help="Cover image bank for title slides.")
    parser.add_argument("--image-bank", default=rel(DEFAULT_IMAGE_BANK), help="Body/CTA image bank.")
    parser.add_argument("--style", choices=["native", "editorial"], default="native")
    parser.add_argument("--native-text-mode", choices=["stroked", "stickers", "tiktok", "tiktok-box"], default="tiktok")
    parser.add_argument("--render", action="store_true", help="Render slides after writing JSON specs.")
    parser.add_argument("--require-images", action="store_true", help="Fail render if no photo-bank images are found.")
    parser.add_argument("--python", default=default_python(), help="Python interpreter used for child tools.")
    args = parser.parse_args()
    c.set_tool("blob_manual_pack")

    copy_file = resolve_repo_path(args.copy_file)
    if not copy_file or not copy_file.exists():
        c.fail(f"Copy file not found: {copy_file}", code="not_found")

    campaign_slug = slugify(args.campaign)
    spec_dir = resolve_repo_path(args.spec_dir, DEFAULT_CAROUSELS_ROOT / f"{args.date}-{campaign_slug}")
    ready_dir = resolve_repo_path(args.ready_dir, DEFAULT_READY_ROOT / f"{args.date}-{campaign_slug}")
    assert spec_dir and ready_dir

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.account):
        c.fail("--account must be a safe account slug.", code="bad_input", exit_code=2)
    specs = parse_decks(
        copy_file.read_text(encoding="utf-8"),
        copy_file,
        campaign_slug,
        account=args.account,
    )
    spec_paths = write_specs(specs, spec_dir)
    hook_bank, image_bank = campaign_default_banks(campaign_slug, args.hook_bank, args.image_bank)
    data = {
        "copy_file": rel(copy_file),
        "campaign": campaign_slug,
        "account": args.account,
        "count": len(spec_paths),
        "spec_dir": rel(spec_dir),
        "specs": [rel(path) for path in spec_paths],
        "hook_bank": hook_bank,
        "image_bank": image_bank,
    }

    if args.render:
        render_cmd = [
            args.python,
            "tools/blob_render_carousel.py",
            "--in-dir", rel(spec_dir),
            "--out-root", rel(ready_dir),
            "--hook-bank", hook_bank,
            "--image-bank", image_bank,
            "--style", args.style,
            "--native-text-mode", args.native_text_mode,
        ]
        if args.require_images:
            render_cmd.append("--require-images")
        render_data = run_enveloped(render_cmd)
        review_page = write_review_page(ready_dir, copy_file, spec_dir, render_data, campaign_slug)
        data.update({
            "ready_dir": rel(ready_dir),
            "review_page": rel(review_page),
            "render": render_data,
        })

    c.emit(data)


if __name__ == "__main__":
    main()
