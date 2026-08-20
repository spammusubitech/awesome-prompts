#!/usr/bin/env python3
"""blob_make_pack - one-command Blob carousel production pack.

This is the convenience wrapper for the local workflow:

  ideas markdown -> carousel specs -> rendered TikTok slides -> latest review page

It intentionally does not auto-publish. It writes a review dashboard so the
next step is easy to find and inspect.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ACCOUNT_ROOT = REPO_ROOT / "workspace" / "accounts" / "blob"
DEFAULT_IDEAS_DIR = DEFAULT_ACCOUNT_ROOT / "trendwatch" / "ideas"
DEFAULT_CAROUSELS_ROOT = DEFAULT_ACCOUNT_ROOT / "production" / "carousels"
DEFAULT_READY_ROOT = DEFAULT_ACCOUNT_ROOT / "production" / "ready"
DEFAULT_HOOK_BANK = DEFAULT_ACCOUNT_ROOT / "production" / "photo-banks" / "hooks"
DEFAULT_IMAGE_BANK = DEFAULT_ACCOUNT_ROOT / "production" / "photo-banks" / "lifestyle"
CODEX_PYTHON = Path.home() / ".cache" / "codex-runtimes" / "codex-primary-runtime" / "dependencies" / "python" / "bin" / "python3"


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


def latest_markdown(directory: Path) -> Path:
    files = sorted(directory.glob("*.md"))
    if not files:
        c.fail(f"No idea files found in {rel(directory)}", code="not_found")
    return files[-1]


def image_count(path: Path | None) -> int:
    if not path or not path.exists():
        return 0
    exts = {".jpg", ".jpeg", ".png", ".webp"}
    return sum(1 for item in path.rglob("*") if item.suffix.lower() in exts)


def default_python() -> str:
    return str(CODEX_PYTHON if CODEX_PYTHON.exists() else Path(sys.executable))


def run_enveloped(cmd: list[str]) -> dict:
    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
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
            tool=envelope.get("tool"),
            details=error,
            stderr=proc.stderr[-1200:],
            exit_code=proc.returncode,
        )
    return envelope["data"]


def href_from(review_dir: Path, target: Path) -> str:
    relative = os.path.relpath(target, review_dir)
    return quote(relative, safe="/._-#")


def maybe_link(review_dir: Path, label: str, target: Path) -> str:
    if target.exists():
        return f'<a href="{href_from(review_dir, target)}">{html.escape(label)}</a>'
    return f"<span>{html.escape(label)} not found</span>"


def read_caption(path: Path) -> str:
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8").strip()
    return text[:500]


def write_review_page(
    review_dir: Path,
    run_manifest: dict,
    render_data: dict,
    ideas_file: Path,
    spec_dir: Path,
    ready_dir: Path,
) -> Path:
    review_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).isoformat()
    rendered = render_data.get("rendered", [])
    research_dir = DEFAULT_ACCOUNT_ROOT / "trendwatch"
    run_date = run_manifest["date"]
    research_links = [
        ("Ideas file", ideas_file),
        ("Trend report", research_dir / "trends" / f"{run_date}.md"),
        ("Collection status", research_dir / "trends" / f"{run_date}-collection-status.md"),
        ("Experiments log", research_dir / "experiments.md"),
    ]

    cards = []
    for item in rendered:
        deck_dir = REPO_ROOT / item["output_dir"]
        preview = REPO_ROOT / item["preview"]
        caption = REPO_ROOT / item["caption"]
        prompts = REPO_ROOT / item["image_prompts"]
        content_manifest = deck_dir / "content-manifest.json"
        slides_zip = REPO_ROOT / item["slides_zip"] if item.get("slides_zip") else deck_dir / "slides.zip"
        source_spec = None
        manifest_path = deck_dir / "render-manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            source_spec = REPO_ROOT / manifest["source_spec"]
        slide_links = []
        for idx, slide in enumerate(item.get("slides", []), start=1):
            slide_path = REPO_ROOT / slide
            slide_links.append(f'<a href="{href_from(review_dir, slide_path)}">slide {idx:02d}</a>')
        cards.append(
            f"""
            <article class="deck">
              <h2>{html.escape(item.get("title") or deck_dir.name)}</h2>
              <a class="preview" href="{href_from(review_dir, preview)}">
                <img src="{href_from(review_dir, preview)}" alt="{html.escape(item.get("title") or "Carousel preview")} preview">
              </a>
              <div class="links">
                {maybe_link(review_dir, "deck folder", deck_dir)}
                {maybe_link(review_dir, "caption", caption)}
                {maybe_link(review_dir, "image prompts", prompts)}
                {maybe_link(review_dir, "content manifest", content_manifest)}
                {maybe_link(review_dir, "download slides zip", slides_zip)}
                {maybe_link(review_dir, "source spec", source_spec) if source_spec else ""}
              </div>
              <div class="slides">{' '.join(slide_links)}</div>
              <pre>{html.escape(read_caption(caption))}</pre>
            </article>
            """
        )

    research_html = "\n".join(
        f"<li>{maybe_link(review_dir, label, path)}</li>" for label, path in research_links
    )
    command_html = html.escape(run_manifest["command"])
    batch_zip = REPO_ROOT / render_data["batch_slides_zip"] if render_data.get("batch_slides_zip") else None
    batch_zip_html = maybe_link(review_dir, "download all slides", batch_zip) if batch_zip else "<span>download all slides not found</span>"
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Blob Carousel Pack - {html.escape(run_date)}</title>
  <style>
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif;
      background: #f5f2ec;
      color: #181716;
    }}
    header {{
      padding: 32px 36px 18px;
      border-bottom: 1px solid #ded7cb;
      background: #fffdfa;
    }}
    h1 {{ margin: 0 0 8px; font-size: 30px; }}
    p {{ max-width: 820px; line-height: 1.45; color: #56514b; }}
    main {{ padding: 28px 36px 44px; }}
    .meta, .deck {{
      background: #fffdfa;
      border: 1px solid #ded7cb;
      border-radius: 8px;
      padding: 18px;
      margin-bottom: 18px;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 18px;
      align-items: start;
    }}
    .deck h2 {{ margin: 0 0 12px; font-size: 20px; }}
    .preview img {{
      width: 100%;
      display: block;
      border-radius: 6px;
      background: #eee;
    }}
    .links, .slides {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 12px;
    }}
    a {{
      color: #111;
      text-decoration: none;
      border-bottom: 1px solid #111;
    }}
    .links a, .slides a {{
      border: 1px solid #d5cec3;
      border-radius: 999px;
      padding: 6px 10px;
      background: #fff;
    }}
    pre {{
      white-space: pre-wrap;
      background: #f4f0e8;
      border-radius: 6px;
      padding: 12px;
      font-size: 13px;
      line-height: 1.35;
      color: #3a3631;
      overflow: auto;
    }}
    code {{
      background: #f4f0e8;
      padding: 2px 5px;
      border-radius: 4px;
    }}
  </style>
</head>
<body>
  <header>
    <h1>Blob Carousel Pack - {html.escape(run_date)}</h1>
    <p>Generated {len(rendered)} review-ready TikTok carousel decks from the latest Blob ideas. Review here, then send selected slides/captions to TikTok or Postiz as drafts.</p>
  </header>
  <main>
    <section class="meta">
      <h2>Run Summary</h2>
      <p><strong>Generated:</strong> {html.escape(generated_at)}</p>
      <p><strong>Specs:</strong> {maybe_link(review_dir, rel(spec_dir), spec_dir)}</p>
      <p><strong>Rendered output:</strong> {maybe_link(review_dir, rel(ready_dir), ready_dir)}</p>
      <p><strong>Batch download:</strong> {batch_zip_html}</p>
      <p><strong>Command:</strong> <code>{command_html}</code></p>
      <h3>Research Inputs</h3>
      <ul>{research_html}</ul>
    </section>
    <section class="grid">
      {''.join(cards)}
    </section>
  </main>
</body>
</html>
"""
    page_path = review_dir / "index.html"
    page_path.write_text(page, encoding="utf-8")
    return page_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Blob carousel specs, render slides, and write a latest review page.")
    parser.add_argument("--ideas-file", help="Ideas markdown file. Defaults to latest workspace/accounts/blob/trendwatch/ideas/*.md.")
    parser.add_argument("--date", default=date.today().isoformat(), help="Batch date used for default folders.")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--cta-policy", choices=["all", "mixed", "none"], default="mixed")
    parser.add_argument("--hook-bank", default=rel(DEFAULT_HOOK_BANK))
    parser.add_argument("--image-bank", default=rel(DEFAULT_IMAGE_BANK))
    parser.add_argument("--carousels-dir", help="Spec output directory. Defaults to workspace/accounts/blob/production/carousels/YYYY-MM-DD.")
    parser.add_argument("--ready-dir", help="Rendered output directory. Defaults to workspace/accounts/blob/production/ready/YYYY-MM-DD-photo-bank.")
    parser.add_argument("--review-dir", default=rel(DEFAULT_READY_ROOT / "latest"), help="Review page directory.")
    parser.add_argument("--style", choices=["native", "editorial"], default="native")
    parser.add_argument("--native-text-mode", choices=["stroked", "stickers", "tiktok", "tiktok-box"], default="tiktok")
    parser.add_argument("--allow-placeholder-images", action="store_true", help="Render layout-only fallback images if photo banks are empty.")
    parser.add_argument("--python", default=default_python(), help="Python interpreter used for child tools.")
    args = parser.parse_args()
    c.set_tool("blob_make_pack")

    ideas_file = resolve_repo_path(args.ideas_file) if args.ideas_file else latest_markdown(DEFAULT_IDEAS_DIR)
    if not ideas_file or not ideas_file.exists():
        c.fail(f"Ideas file not found: {ideas_file}", code="not_found")

    hook_bank = resolve_repo_path(args.hook_bank)
    image_bank = resolve_repo_path(args.image_bank)
    total_images = image_count(hook_bank) + image_count(image_bank)
    if total_images == 0 and not args.allow_placeholder_images:
        c.fail(
            "No photo-bank images found. Add images to workspace/accounts/blob/production/photo-banks/hooks or lifestyle, or pass --allow-placeholder-images.",
            code="missing_photo_bank",
        )

    spec_dir = resolve_repo_path(args.carousels_dir, DEFAULT_CAROUSELS_ROOT / args.date)
    ready_dir = resolve_repo_path(args.ready_dir, DEFAULT_READY_ROOT / f"{args.date}-photo-bank")
    review_dir = resolve_repo_path(args.review_dir, DEFAULT_READY_ROOT / "latest")
    assert spec_dir and ready_dir and review_dir

    briefs_cmd = [
        args.python,
        "tools/blob_carousel_briefs.py",
        "--ideas-file", rel(ideas_file),
        "--out-dir", rel(spec_dir),
        "--limit", str(args.limit),
        "--date", args.date,
        "--cta-policy", args.cta_policy,
    ]
    briefs_data = run_enveloped(briefs_cmd)

    render_cmd = [
        args.python,
        "tools/blob_render_carousel.py",
        "--in-dir", rel(spec_dir),
        "--out-root", rel(ready_dir),
        "--style", args.style,
        "--native-text-mode", args.native_text_mode,
    ]
    if hook_bank:
        render_cmd.extend(["--hook-bank", rel(hook_bank)])
    if image_bank:
        render_cmd.extend(["--image-bank", rel(image_bank)])
    if not args.allow_placeholder_images:
        render_cmd.append("--require-images")
    render_data = run_enveloped(render_cmd)

    command = " ".join(quote(part) if " " in part else part for part in sys.argv)
    run_manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "date": args.date,
        "command": f"python3 {command}",
        "ideas_file": rel(ideas_file),
        "spec_dir": rel(spec_dir),
        "ready_dir": rel(ready_dir),
        "review_dir": rel(review_dir),
        "limit": args.limit,
        "cta_policy": args.cta_policy,
        "style": args.style,
        "native_text_mode": args.native_text_mode,
        "photo_bank_images": total_images,
        "briefs": briefs_data,
        "render": render_data,
    }
    review_page = write_review_page(review_dir, run_manifest, render_data, ideas_file, spec_dir, ready_dir)
    (review_dir / "latest-run.json").write_text(
        json.dumps(run_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    c.emit({
        "date": args.date,
        "count": render_data.get("count", 0),
        "ideas_file": rel(ideas_file),
        "spec_dir": rel(spec_dir),
        "ready_dir": rel(ready_dir),
        "review_page": rel(review_page),
        "photo_bank_images": total_images,
        "batch_slides_zip": render_data.get("batch_slides_zip"),
        "native_text_mode": args.native_text_mode,
    })


if __name__ == "__main__":
    main()
