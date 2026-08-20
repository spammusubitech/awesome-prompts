#!/usr/bin/env python3
"""busydadfinance_make_pack - local finance carousel seed run.

This creates one offline Busydadfinance batch:
  seed signals -> ideas -> 7-slide carousel specs -> rendered TikTok slides
  -> local digest/review page.

It intentionally avoids live financial advice and does not publish anything.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS_ROOT = REPO_ROOT / "workspace" / "accounts"
TRENDWATCH_ROOT = ACCOUNTS_ROOT / "busydadfinance" / "trendwatch"
PRODUCTION_ROOT = ACCOUNTS_ROOT / "busydadfinance" / "production"
PHOTO_BANK_ROOT = PRODUCTION_ROOT / "photo-banks"
PHOTO_POLICY_VERSION = "busy-dad-private-static-scenes-v1"
COVER_SUBJECT_CLEARANCE_RULE = (
    "Never place carousel text over Dad's head or his daughter's head. "
    "Reposition the text or choose another approved cover."
)
SCROLL_STOP_LABEL_RULE = (
    "Use an optional short scroll-stopping label only when it sharpens a contrarian "
    "or identity-specific point. The main hook must still work without the label."
)
DEFAULT_HOOK_BANK = PHOTO_BANK_ROOT / "hooks" / "back-facing-dad-and-daughter"
DEFAULT_IMAGE_BANK = PHOTO_BANK_ROOT / "lifestyle" / "approved"
MOTION_EXTENSIONS = {".mov", ".mp4", ".m4v", ".avi", ".hevc"}
CODEX_PYTHON = Path.home() / ".cache" / "codex-runtimes" / "codex-primary-runtime" / "dependencies" / "python" / "bin" / "python3"

SEED_SIGNALS = [
    {
        "title": "The hidden cost of responsible money behavior",
        "why": "The account's strongest posts expose what optimization costs in time, flexibility, family presence, or mental bandwidth.",
    },
    {
        "title": "Early retirement without hustle-core",
        "why": "The strongest angle is calm freedom math, not flexing or unrealistic guarantees.",
    },
    {
        "title": "Investing basics for exhausted parents",
        "why": "Parents want simple defaults because decision fatigue is already high.",
    },
    {
        "title": "Concrete numbers and mechanisms",
        "why": "A dollar amount, rate, or explicit cause-and-effect earns the right to use denser copy.",
    },
    {
        "title": "Family tradeoff reframes",
        "why": "Parent audiences engage with time, daycare, college, housing, and spouse alignment tradeoffs.",
    },
    {
        "title": "Quiet wealth over looking rich",
        "why": "Aspirational but practical. Fits early-retirement and investing without cringe.",
    },
]

HOOK_FORMULAS = [
    "You can earn more money. You cannot make your kids little again.",
    "The responsible money move that quietly costs your family time.",
    "A paid-off house is not always the safest choice.",
    "The budget is not the goal. More breathing room is.",
    "Build wealth without turning your life into a spreadsheet.",
]

IDEAS = [
    {
        "title": "Your kid does not need you rich. They need you consistent",
        "source_pattern": "Identity reframe for parent finance.",
        "target_theme": "parent money habits / long-term investing",
        "hook": "Your kid does not need you rich. They need you consistent.",
        "closing": "Consistency compounds, even when family life is loud.",
        "cta": "Save this if you are building quiet wealth while raising kids.",
        "caption_thesis": "The best family money plan is not the most impressive one. It is the one that still runs when work is busy and the house is loud.",
        "caption_nuance": "Automate the important pieces, keep enough cash for real life, and let consistency do more of the work.",
        "test_variants": "Your family does not need flashy money; Your kid needs your money system to be boring; The dad finance reset nobody posts.",
        "slides": [
            ("You do not need a perfect plan", "You need a few money defaults that still work when the house is loud."),
            ("Automate before motivation disappears", "Savings, investing, and bills should not depend on a calm Tuesday."),
            ("Protect the emergency fund first", "A boring cash buffer turns a bad week into a solvable week."),
            ("Invest like your future is busy", "Simple, recurring contributions beat waiting for the perfect market take."),
            ("Talk about money without making it weird", "Kids notice calm consistency more than perfect spreadsheets."),
        ],
        "visuals": [
            "Kitchen table with coffee, lunchbox, laptop, and notebook; faceless parent finance setup.",
            "Phone calendar reminder beside family budget notebook and coffee.",
            "Envelope, kids backpack, and simple emergency fund checklist on a counter.",
            "Laptop open to a simple spreadsheet, phone face-down, warm morning light.",
            "Parent writing a short money note at night after kids are asleep, face cropped out.",
            "Clean desk with family photo turned away, notebook, and calculator.",
            "Simple save/share end slide over desk, coffee, and budget notebook.",
        ],
    },
    {
        "title": "The boring money moves that buy your family freedom",
        "source_pattern": "Saveable listicle with early-retirement payoff.",
        "target_theme": "financial independence / family systems",
        "hook": "The boring money moves that buy your family freedom.",
        "closing": "Money is useful when it gives your family more control over its week.",
        "cta": "Save this as a reminder of what the boring work is buying.",
        "caption_thesis": "Quiet wealth is mostly a widening gap between what comes in and what your family needs—then investing that gap consistently.",
        "caption_nuance": "The payoff is not a prettier spreadsheet. It is having more choices about how your family spends its time.",
        "test_variants": "Money moves that make life less expensive later; The boring path to more family options; Quiet wealth moves for busy parents.",
        "slides": [
            ("Know the monthly burn", "Freedom starts with knowing what your family actually needs to live."),
            ("Increase the gap", "More income helps. Lower fixed costs help too. The gap is what buys options."),
            ("Invest the gap automatically", "The money that waits for permission usually gets spent by real life."),
            ("Avoid lifestyle creep by default", "Let upgrades be intentional instead of automatic after every raise."),
            ("Buy back time first", "The goal is not a prettier spreadsheet. It is more control over your week."),
        ],
        "visuals": [
            "Faceless parent at a desk with budget notebook, coffee, and kids school paper.",
            "Simple monthly expense list on paper next to laptop and wallet.",
            "Payday automation checklist beside phone and calendar.",
            "Closet, travel bag, or family home detail showing quiet wealth, not luxury flexing.",
            "Parent walking with coffee before school dropoff, face not visible.",
            "Notebook titled time options with calculator and laptop.",
            "Saveable checklist end slide over clean finance desk.",
        ],
    },
    {
        "title": "Early retirement for parents starts with one number",
        "source_pattern": "One-number educational hook.",
        "target_theme": "early retirement / financial independence",
        "hook": "Early retirement for parents starts with one number.",
        "closing": "The number is a compass, not a score.",
        "cta": "Save this and run your own numbers.",
        "caption_thesis": "A useful financial-independence target starts with what your family actually spends, not a number borrowed from somebody online.",
        "caption_nuance": "Use it to make tradeoffs clearer, then leave room for childcare, healthcare, housing, and the parts of family life that do not stay predictable.",
        "test_variants": "The family FI number nobody wants to calculate; Parents need this number before investing more; Your retirement math starts here.",
        "slides": [
            ("Start with annual spending", "Not your income. Not your dream number. What your family actually spends."),
            ("Separate needs from choices", "Housing, food, childcare, insurance, and transport are different from upgrades."),
            ("Estimate the freedom target", "Many FI conversations start around annual spending times 25, then adjust for reality."),
            ("Build margin for kids", "Healthcare, childcare, college help, and housing can change the math."),
            ("Use the number to make tradeoffs", "Once the target is visible, raises, side income, and spending cuts get clearer."),
        ],
        "visuals": [
            "Calculator, family budget notebook, and coffee on kitchen counter, no face.",
            "Paper with annual spending categories beside laptop.",
            "Minimal spreadsheet with large number blurred or abstracted, phone face-down.",
            "Kids backpack, insurance paperwork, and notebook on a table.",
            "Parent reviewing numbers late evening, cropped hands only.",
            "Simple tradeoff list on paper with pen and coffee.",
            "Simple save/share end slide over clean desk.",
        ],
    },
    {
        "title": "Stop making investing harder than bedtime",
        "source_pattern": "Parent-specific analogy for investing basics.",
        "target_theme": "beginner investing / parent systems",
        "hook": "Stop making investing harder than bedtime.",
        "closing": "A boring plan leaves more attention for your actual life.",
        "cta": "Save this as a simple investing sanity check.",
        "caption_thesis": "Most busy parents do not need a more exciting investing process. They need a simple one they can keep using.",
        "caption_nuance": "Automate contributions, respect your family's cash needs, and stop treating every market move like a decision you have to make.",
        "test_variants": "Investing basics for dads who are tired; Your portfolio does not need drama; Make investing boring enough to repeat.",
        "slides": [
            ("Pick the boring default", "A simple diversified plan beats constantly hunting for the clever move."),
            ("Automate the contribution", "If it only happens when life is calm, it will not happen often enough."),
            ("Stop checking like it is a score", "Your kid's bedtime is chaotic enough. Your portfolio does not need hourly drama."),
            ("Increase slowly when life allows", "Raises, bonuses, and paid-off debt can become contribution bumps."),
            ("Stay humble about risk", "Emergency cash and insurance matter because families do not live in spreadsheets."),
        ],
        "visuals": [
            "Evening desk with coffee, laptop, children's book, and investing notebook.",
            "Phone automation reminder beside brokerage paperwork with no readable account data.",
            "Closed laptop and phone face-down on nightstand after kids bedtime.",
            "Pay raise note and contribution checklist on desk.",
            "Insurance folder, emergency fund note, and calculator.",
            "Calm parent finance workspace with muted neutral colors.",
            "Save/share end slide over family finance flat lay.",
        ],
    },
    {
        "title": "If daycare is wrecking your budget, zoom out first",
        "source_pattern": "Specific parent pain point with practical reframing.",
        "target_theme": "childcare costs / family budgeting",
        "hook": "If daycare is wrecking your budget, zoom out first.",
        "closing": "Daycare is a season. Plan now for what comes after it.",
        "cta": "Send this to a parent who is trying to make the math work.",
        "caption_thesis": "Daycare can make a healthy income feel broken, but it is usually a season—not a permanent verdict on your finances.",
        "caption_nuance": "Protect the basics, keep good habits alive where you can, and decide now where that cash flow goes when the cost finally drops.",
        "test_variants": "Daycare is expensive, but do not panic-budget; The childcare budget reset; Before daycare makes you quit investing.",
        "slides": [
            ("Treat it like a season", "Childcare can be brutal, but it is not always a permanent line item."),
            ("Look at household cash flow", "The question is not only daycare cost. It is what the whole month can support."),
            ("Protect the basics", "Emergency fund, insurance, and debt minimums matter before optimization."),
            ("Keep investing alive if possible", "Even a smaller automated contribution keeps the habit from disappearing."),
            ("Plan the post-daycare bump", "Decide now where that money goes when the cost drops."),
        ],
        "visuals": [
            "Kids backpack, daycare paperwork, coffee, and family calendar on counter.",
            "Monthly cash-flow notebook beside laptop and lunchbox.",
            "Emergency fund checklist and insurance folder on desk.",
            "Small investing automation note with calendar reminder.",
            "Notebook page titled after daycare money plan.",
            "Parent packing bag before school dropoff, face cropped out.",
            "End slide over family budget desk with save prompt.",
        ],
    },
]


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def slugify(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-")[:82] or "carousel"


def resolve_repo_path(value: str | None, default: Path) -> Path:
    if not value:
        return default
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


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


def split_table_row(line: str) -> list[str]:
    return [part.strip() for part in line.strip().strip("|").split("|")]


def parse_ranked_tables(competitors_dir: Path, limit: int = 8) -> list[dict]:
    if not competitors_dir.exists():
        return []
    rows: list[dict] = []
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
            rows.append({
                "source": rel(path),
                "rank": data.get("rank", ""),
                "date": data.get("date", ""),
                "url": data.get("url", ""),
                "views": data.get("views", ""),
                "engagement": data.get("engagement", ""),
                "freshness": data.get("freshness", ""),
                "attribution": data.get("attribution", ""),
                "hook": data.get("hook/caption", "") or data.get("caption", ""),
                "why": "Ranked source from the local competitor/manual URL table.",
                "type": "live_ranked_video",
            })
    return rows[:limit]


def write_trend_files(run_date: str) -> tuple[Path, Path, Path]:
    trends_dir = TRENDWATCH_ROOT / "trends"
    ideas_dir = TRENDWATCH_ROOT / "ideas"
    trends_dir.mkdir(parents=True, exist_ok=True)
    ideas_dir.mkdir(parents=True, exist_ok=True)

    trend_path = trends_dir / f"{run_date}.md"
    status_path = trends_dir / f"{run_date}-collection-status.md"
    ideas_path = ideas_dir / f"{run_date}.md"

    live_rows = parse_ranked_tables(TRENDWATCH_ROOT / "competitors", limit=6)
    collection_lines = [
        "- Direct URL/account collection produced live ranked source rows.",
        "- Use the linked source posts as seed examples for what to mine next.",
        "- Treat these as directional outperformers until a broader account/category pull exists.",
    ] if live_rows else [
        "- This is a local seed report.",
        "- No live TikTok scraping was run for this batch.",
        "- Treat these as seed outperformer patterns until direct URLs or account pulls are added.",
    ]

    trend_lines = [
        f"# Busydadfinance Trend Report - {run_date}",
        "",
        "## Collection Status",
        *collection_lines,
        "",
    ]
    if live_rows:
        trend_lines.extend([
            "## Live Source Posts",
            "",
        ])
        for idx, item in enumerate(live_rows, start=1):
            trend_lines.extend([
                f"{idx}. {item.get('hook') or 'Ranked finance post'}",
                f"   - URL: {item.get('url', '')}",
                f"   - Views: {item.get('views', '')}",
                f"   - Engagement: {item.get('engagement', '')}",
                f"   - Freshness: {item.get('freshness', '')}",
            ])
        trend_lines.append("")

    trend_lines.extend([
        "",
        "## Target Patterns To Mine",
    ])
    for idx, item in enumerate(SEED_SIGNALS, start=1):
        trend_lines.append(f"{idx}. **{item['title']}**: {item['why']}")
    trend_lines.extend([
        "",
        "## Transferable Hook Formulas",
    ])
    trend_lines.extend(f"- \"{hook}\"" for hook in HOOK_FORMULAS)
    trend_lines.extend([
        "",
        "## Visual Directions",
        "- Faceless parent finance setup: kitchen table, lunchboxes, school paperwork, coffee, laptop, notebook.",
        "- Quiet wealth visuals: simple desk, budget notebook, calculator, family calendar, muted light.",
        "- Avoid luxury flexing, brokerage screenshots with readable balances, and guaranteed-return language.",
        "",
        "## Compliance Notes",
        "- Keep investing content educational.",
        "- Do not imply guaranteed returns, personalized advice, or a specific security recommendation.",
        "- Do not add generic financial-advice disclaimers; use accurate, non-personalized wording instead.",
        "",
    ])
    trend_path.write_text("\n".join(trend_lines), encoding="utf-8")

    if not status_path.exists():
        status_path.write_text(
            "\n".join([
                f"# Busydadfinance Collection Status - {run_date}",
                "",
                f"- **Generated at**: {datetime.now(timezone.utc).isoformat()}",
                "- **Dry run**: true",
                "- **Status**: seed-only local run.",
                "",
                "## Next Step",
                "Add direct TikTok/Reels/Shorts URLs to a manual URL file, then rank true outperformers.",
                "",
            ]),
            encoding="utf-8",
        )

    idea_lines = [f"# Busydadfinance Ideas - {run_date}", "", "## Fresh Ideation", ""]
    for idx, idea in enumerate(IDEAS, start=1):
        idea_lines.extend([
            f"### Idea {idx} - {idea['title']}",
            f"- **Source pattern**: {idea['source_pattern']}",
            "- **Reference videos**: NONE - seeded from local Busydadfinance strategy until first live pass.",
            f"- **Target theme**: {idea['target_theme']}.",
            f"- **Hook (0-5s)**: \"{idea['hook']}\"",
            "- **Format**: 7-slide faceless carousel.",
            f"- **CTA**: \"{idea['cta']}\"",
            "- **Sound**: trending sound TBD - check day-of-posting.",
            "- **Production difficulty**: easy.",
            "- **Hypothesized impact**: medium-high - specific parent finance pain plus saveable framework.",
            f"- **Test variants**: {idea['test_variants']}",
            "",
        ])
    ideas_path.write_text("\n".join(idea_lines), encoding="utf-8")
    return trend_path, status_path, ideas_path


def spec_for(idea: dict, idx: int, ideas_path: Path, run_date: str, cta_enabled: bool) -> dict:
    hook_label = str(idea.get("hook_label") or "").strip()
    cover_slide = {
        "slide": 1,
        "role": "cover",
        "text": idea["hook"],
        "visual_direction": idea["visuals"][0],
        "protect_subject_heads": True,
        "design_notes": (
            "Large native TikTok-style text over a faceless parent finance photo. "
            + COVER_SUBJECT_CLEARANCE_RULE
        ),
    }
    if hook_label:
        cover_slide["hook_label"] = hook_label
        cover_slide["text_blocks"] = [hook_label, idea["hook"]]
        cover_slide["design_notes"] += " " + SCROLL_STOP_LABEL_RULE
    slides = [cover_slide]
    for slide_num, ((headline, body), visual) in enumerate(zip(idea["slides"], idea["visuals"][1:6]), start=2):
        slides.append({
            "slide": slide_num,
            "role": "body",
            "headline": headline,
            "text": body,
            "visual_direction": visual,
            "design_notes": "Keep it practical, specific, and educational. No guaranteed outcome claims.",
        })
    slides.append({
        "slide": 7,
        "role": "cta",
        "headline": idea["closing"],
        "text": idea["cta"] if cta_enabled else "",
        "visual_direction": idea["visuals"][6],
        "design_notes": "Close the thesis with a standalone payoff. A save or send prompt is optional; never use a generic follow CTA.",
    })
    caption = (
        f"{idea['caption_thesis']}\n\n"
        f"{idea['caption_nuance']}"
    )
    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_idea_file": rel(ideas_path),
        "idea_number": idx,
        "title": idea["title"],
        "target_theme": idea["target_theme"],
        "reference_trend_or_source": idea["source_pattern"],
        "format": "7-slide faceless aesthetic carousel",
        "platforms": ["TikTok carousel", "Instagram carousel/Reels"],
        "hook_label": hook_label or None,
        "cover_text": idea["hook"],
        "final_cta": idea["closing"],
        "blob_plug": "None. This is a Busydadfinance creator pack.",
        "faceless_image_notes": [
            "Use faceless parent finance visuals: hands, desk, kitchen counter, budget notebook, laptop, coffee, school paperwork.",
            "Avoid readable bank balances, specific security recommendations, luxury flexing, or guaranteed-return claims.",
            "The current local image bank may be generic. Replace with dad/parent finance photos before posting if needed.",
        ],
        "slides": slides,
        "caption": caption,
        "notes": {
            "sound": "Trending sound TBD - check day-of-posting.",
            "production_difficulty": "easy",
            "test_variants": idea["test_variants"],
            "out_date": run_date,
            "cta_enabled": cta_enabled,
            "creative_policy": "busy-dad-account-audit-v1",
            "caption_policy": "substantive copy; approved high-volume hashtags are added at render time",
        },
    }


def spec_to_markdown(spec: dict) -> str:
    lines = [
        f"# {spec['title']}",
        "",
        f"- **Source idea**: Idea {spec['idea_number']} from `{spec['source_idea_file']}`",
        f"- **Target theme**: {spec['target_theme']}",
        f"- **Reference trend/source**: {spec['reference_trend_or_source']}",
        f"- **Format**: {spec['format']}",
        *([f"- **Hook label**: {spec['hook_label']}"] if spec.get("hook_label") else []),
        f"- **Cover text**: {spec['cover_text']}",
        f"- **Final CTA**: {spec['final_cta']}",
        "",
        "## Slides",
        "",
    ]
    for slide in spec["slides"]:
        text = slide.get("headline") or slide["text"]
        body = slide.get("text") if slide.get("headline") else ""
        lines.extend([
            f"### Slide {slide['slide']} - {slide['role'].title()}",
            f"- **Text**: {text}",
        ])
        if body and body != text:
            lines.append(f"- **Body**: {body}")
        lines.extend([
            f"- **Visual direction**: {slide['visual_direction']}",
            f"- **Design notes**: {slide['design_notes']}",
            "",
        ])
    lines.extend(["## Caption", "", spec["caption"], ""])
    return "\n".join(lines)


def write_specs(run_date: str, ideas_path: Path, limit: int, cta_policy: str) -> tuple[Path, list[dict]]:
    out_dir = PRODUCTION_ROOT / "carousels" / run_date
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = []
    written = []
    for zero_idx, idea in enumerate(IDEAS[:limit]):
        idx = zero_idx + 1
        cta_enabled = cta_policy == "all" or (cta_policy == "mixed" and zero_idx % 2 == 0)
        spec = spec_for(idea, idx, ideas_path, run_date, cta_enabled)
        specs.append(spec)
        slug = slugify(f"{idx}-{idea['title']}")
        json_path = out_dir / f"{slug}.json"
        md_path = out_dir / f"{slug}.md"
        json_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        md_path.write_text(spec_to_markdown(spec), encoding="utf-8")
        written.append({
            "idea_number": idx,
            "title": spec["title"],
            "markdown": rel(md_path),
            "json": rel(json_path),
        })
    (out_dir / "index.md").write_text(
        "# Busydadfinance Carousel Batch\n\n" + "\n".join(
            f"- [Idea {item['idea_number']}: {item['title']}]({Path(item['markdown']).name})"
            for item in written
        ) + "\n",
        encoding="utf-8",
    )
    (out_dir / "batch-manifest.json").write_text(
        json.dumps({
            "batch_date": run_date,
            "ideas_file": rel(ideas_path),
            "output_dir": rel(out_dir),
            "count": len(written),
            "files": written,
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return out_dir, specs


def read_caption(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()[:520]


def escape(value) -> str:
    return html.escape("" if value is None else str(value))


def write_review_page(review_dir: Path, run_manifest: dict) -> Path:
    review_dir.mkdir(parents=True, exist_ok=True)
    rendered = run_manifest["render"].get("rendered", [])
    cards = []
    for item in rendered:
        deck_dir = REPO_ROOT / item["output_dir"]
        preview = REPO_ROOT / item["preview"]
        caption = REPO_ROOT / item["caption"]
        prompts = REPO_ROOT / item["image_prompts"]
        slides_zip = REPO_ROOT / item["slides_zip"] if item.get("slides_zip") else deck_dir / "slides.zip"
        slide_links = []
        for idx, slide in enumerate(item.get("slides", []), start=1):
            slide_path = REPO_ROOT / slide
            slide_links.append(f'<a href="{href_from(review_dir, slide_path)}">slide {idx:02d}</a>')
        cards.append(f"""
        <article class="deck">
          <h2>{html.escape(item.get("title") or deck_dir.name)}</h2>
          <a class="preview" href="{href_from(review_dir, preview)}">
            <img src="{href_from(review_dir, preview)}" alt="{html.escape(item.get("title") or "Carousel preview")} preview">
          </a>
          <div class="links">
            <a href="{href_from(review_dir, deck_dir)}">deck folder</a>
            <a href="{href_from(review_dir, slides_zip)}">download slides zip</a>
            <a href="{href_from(review_dir, caption)}">caption</a>
            <a href="{href_from(review_dir, prompts)}">image prompts</a>
          </div>
          <div class="slides">{' '.join(slide_links)}</div>
          <pre>{html.escape(read_caption(caption))}</pre>
        </article>
        """)
    batch_zip = REPO_ROOT / run_manifest["render"]["batch_slides_zip"] if run_manifest["render"].get("batch_slides_zip") else None
    batch_zip_html = f'<a href="{href_from(review_dir, batch_zip)}">download all slides</a>' if batch_zip else "<span>download all slides not found</span>"
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Busydadfinance Pack - {html.escape(run_manifest['date'])}</title>
  <style>
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", Arial, sans-serif; background: #f4f2ec; color: #171717; }}
    header {{ padding: 32px 36px 18px; border-bottom: 1px solid #ded7cb; background: #fffdfa; }}
    h1 {{ margin: 0 0 8px; font-size: 30px; }}
    p {{ max-width: 860px; line-height: 1.45; color: #555; }}
    main {{ padding: 28px 36px 44px; }}
    .meta, .deck {{ background: #fffdfa; border: 1px solid #ded7cb; border-radius: 8px; padding: 18px; margin-bottom: 18px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 18px; align-items: start; }}
    .deck h2 {{ margin: 0 0 12px; font-size: 20px; }}
    .preview img {{ width: 100%; display: block; border-radius: 6px; background: #eee; }}
    .links, .slides {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }}
    a {{ color: #111; text-decoration: none; border-bottom: 1px solid #111; }}
    .links a, .slides a {{ border: 1px solid #d5cec3; border-radius: 999px; padding: 6px 10px; background: #fff; }}
    pre {{ white-space: pre-wrap; background: #f4f0e8; border-radius: 6px; padding: 12px; font-size: 13px; line-height: 1.35; color: #333; overflow: auto; }}
    code {{ background: #f4f0e8; padding: 2px 5px; border-radius: 4px; }}
  </style>
</head>
<body>
  <header>
    <h1>Busydadfinance Pack - {html.escape(run_manifest['date'])}</h1>
    <p>Personal finance, early retirement, investing, and parent-specific carousel drafts. Educational content only; review before posting.</p>
  </header>
  <main>
    <section class="meta">
      <h2>Run Summary</h2>
      <p><strong>Generated:</strong> {html.escape(run_manifest['generated_at'])}</p>
      <p><strong>Specs:</strong> <code>{html.escape(run_manifest['spec_dir'])}</code></p>
      <p><strong>Rendered output:</strong> <code>{html.escape(run_manifest['ready_dir'])}</code></p>
      <p><strong>Batch download:</strong> {batch_zip_html}</p>
      <p><strong>Signal mode:</strong> seed patterns, not live ranked videos.</p>
    </section>
    <section class="grid">{''.join(cards)}</section>
  </main>
</body>
</html>
"""
    page_path = review_dir / "index.html"
    page_path.write_text(page, encoding="utf-8")
    return page_path


def write_digest_html(path: Path, digest: dict) -> None:
    base_dir = path.parent
    live_count = sum(1 for item in digest["outperformers"] if item.get("type") == "live_ranked_video" and item.get("url"))
    signal_cards = []
    for idx, item in enumerate(digest["outperformers"], start=1):
        if item.get("type") == "live_ranked_video":
            title = item.get("hook") or item.get("title") or "Ranked video"
            source_link = (
                f'<a class="button primary" href="{escape(item.get("url"))}">Open source post</a>'
                if item.get("url") else
                '<span class="button disabled">No source URL</span>'
            )
            signal_cards.append(f"""
            <article class="signal">
              <div class="rank">#{idx}</div>
              <div>
                <p class="eyebrow">Live ranked source</p>
                <h3>{escape(title)}</h3>
                <p>{escape(item.get("why") or item.get("hook") or "")}</p>
                <div class="actions">
                  {source_link}
                  <a class="button" href="{href_from(base_dir, REPO_ROOT / item.get("source"))}">source notes</a>
                </div>
              </div>
            </article>
            """)
        else:
            signal_cards.append(f"""
            <article class="signal">
              <div class="rank">#{idx}</div>
              <div>
                <p class="eyebrow">Seed signal</p>
                <h3>{escape(item.get("title"))}</h3>
                <p>{escape(item.get("why"))}</p>
                <div class="actions">
                  <a class="button" href="{href_from(base_dir, REPO_ROOT / item.get("source"))}">source report</a>
                </div>
              </div>
            </article>
            """)

    pack_cards = []
    for pack in digest["packs"]:
        slides_zip = pack.get("slides_zip")
        slides_zip_link = (
            f'<a class="button" href="{href_from(base_dir, REPO_ROOT / slides_zip)}">download slides zip</a>'
            if slides_zip else
            '<span class="button disabled">slides zip missing</span>'
        )
        pack_cards.append(f"""
        <article class="pack">
          <a class="preview" href="{href_from(base_dir, REPO_ROOT / pack.get("preview"))}">
            <img src="{href_from(base_dir, REPO_ROOT / pack.get("preview"))}" alt="{escape(pack.get("title"))} contact sheet">
          </a>
          <div class="pack-body">
            <p class="eyebrow">Post-ready pack #{escape(pack.get("rank"))}</p>
            <h3>{escape(pack.get("title"))}</h3>
            <div class="actions">
              <a class="button primary" href="{href_from(base_dir, REPO_ROOT / pack.get("output_dir"))}">deck folder</a>
              {slides_zip_link}
              <a class="button" href="{href_from(base_dir, REPO_ROOT / pack.get("caption"))}">caption</a>
              <a class="button" href="{href_from(base_dir, REPO_ROOT / pack.get("image_prompts"))}">image prompts</a>
            </div>
          </div>
        </article>
        """)

    live_note = (
        f"{live_count} live ranked source link{'s' if live_count != 1 else ''} included."
        if live_count else
        "No live TikTok/Reels links in this run yet; these are seed signals until collection/manual URLs are added."
    )
    batch_slides_zip = digest.get("batch_slides_zip")
    batch_slides_zip_html = (
        f'<a class="button primary" href="{href_from(base_dir, REPO_ROOT / batch_slides_zip)}">download all slides</a>'
        if batch_slides_zip else
        ""
    )
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Busydadfinance Digest - {escape(digest['run_date'])}</title>
  <style>
    :root {{
      color-scheme: light;
      --bg: #f4f2ec;
      --panel: #fffdfa;
      --ink: #171717;
      --muted: #625d55;
      --line: #ded7cb;
      --accent: #263d55;
      --accent-soft: #e7edf4;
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
    .summary-grid span {{
      display: block;
      background: #f4f0e8;
      border-radius: 6px;
      padding: 10px 12px;
      color: var(--muted);
    }}
    strong {{ display: block; color: var(--ink); margin-bottom: 3px; }}
    .section {{ margin-top: 28px; }}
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
    <h1>Busydadfinance Local Digest</h1>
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
        <span><strong>Packs</strong>{len(digest['packs'])}</span>
      </div>
      <div class="actions">
        <a class="button primary" href="{href_from(base_dir, REPO_ROOT / digest.get('review_page'))}">review dashboard</a>
        {batch_slides_zip_html}
        <a class="button" href="{href_from(base_dir, REPO_ROOT / digest.get('trend_report'))}">trend report</a>
        <a class="button" href="{href_from(base_dir, REPO_ROOT / digest.get('collection_status'))}">collection status</a>
      </div>
    </section>
    <section class="section">
      <h2>Outperformers / Signals</h2>
      <div class="signals">{''.join(signal_cards)}</div>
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


def write_digest(review_dir: Path, run_manifest: dict, trend_path: Path, status_path: Path) -> tuple[Path, Path, Path, Path]:
    rendered = run_manifest["render"].get("rendered", [])
    live_rows = parse_ranked_tables(TRENDWATCH_ROOT / "competitors")
    seed_rows = [
        {"type": "seed_pattern", "title": item["title"], "why": item["why"], "source": rel(trend_path)}
        for item in SEED_SIGNALS
    ] + [
        {"type": "seed_hook_formula", "title": hook, "why": "Hook formula to test in parent finance.", "source": rel(trend_path)}
        for hook in HOOK_FORMULAS[:2]
    ]
    digest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_date": run_manifest["date"],
        "primary_category": "personal finance / early retirement / investing / parent money",
        "outperformer_mode": "live_ranked_video" if live_rows else "seed_patterns",
        "trend_report": rel(trend_path),
        "collection_status": rel(status_path),
        "review_page": rel(review_dir / "index.html"),
        "review_page_abs": str(review_dir / "index.html"),
        "batch_slides_zip": run_manifest["render"].get("batch_slides_zip"),
        "outperformers": live_rows or seed_rows,
        "packs": [
            {
                "rank": idx,
                "title": item.get("title"),
                "preview": item.get("preview"),
                "preview_abs": str(REPO_ROOT / item.get("preview")),
                "output_dir": item.get("output_dir"),
                "output_dir_abs": str(REPO_ROOT / item.get("output_dir")),
                "caption": item.get("caption"),
                "image_prompts": item.get("image_prompts"),
                "slides_zip": item.get("slides_zip") or rel(REPO_ROOT / item.get("output_dir") / "slides.zip"),
            }
            for idx, item in enumerate(rendered, start=1)
        ],
    }

    md = [
        f"# Busydadfinance Local Digest - {run_manifest['date']}",
        "",
        "- **Primary category**: personal finance / early retirement / investing / parent money",
        f"- **Generated at**: {digest['generated_at']}",
        f"- **Signal mode**: {digest['outperformer_mode']}",
        f"- **Review dashboard**: `{digest['review_page_abs']}`",
        "",
        "## Outperformers / Signals",
        "",
    ]
    for idx, item in enumerate(digest["outperformers"], start=1):
        if item.get("type") == "live_ranked_video":
            md.extend([
                f"### {idx}. {item.get('hook') or 'Ranked video'}",
                f"- **URL**: {item.get('url', '')}",
                f"- **Views**: {item.get('views', '')}",
                f"- **Engagement**: {item.get('engagement', '')}",
                f"- **Freshness**: {item.get('freshness', '')}",
                f"- **Source**: `{item.get('source', '')}`",
                "",
            ])
        else:
            md.extend([
                f"### {idx}. {item['title']}",
                f"- **Why it matters**: {item['why']}",
                f"- **Source**: `{item['source']}`",
                "",
            ])
    md.extend(["## Post-Ready Packs", ""])
    for pack in digest["packs"]:
        md.extend([
            f"### {pack['rank']}. {pack['title']}",
            f"- **Preview**: `{pack['preview_abs']}`",
            f"- **Folder**: `{pack['output_dir_abs']}`",
            f"- **Caption**: `{pack['caption']}`",
            f"- **Image prompts**: `{pack['image_prompts']}`",
            f"- **Slides ZIP**: `{pack.get('slides_zip', '')}`",
            "",
        ])
    md.extend([
        "## Notes",
        "",
        "- Current visuals use the existing local lifestyle photo bank. Replace with parent/dad finance images for final posting if the generic photos feel off-niche.",
        "- Captions omit generic financial-advice disclaimers and use only the account's approved high-volume hashtag set.",
        "",
    ])

    md_path = review_dir / "digest.md"
    html_path = review_dir / "digest.html"
    json_path = review_dir / "digest.json"
    slack_path = review_dir / "slack-payload.json"
    md_path.write_text("\n".join(md), encoding="utf-8")
    write_digest_html(html_path, digest)
    json_path.write_text(json.dumps(digest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    slack = {
        "text": f"Busydadfinance local digest ready: {len(digest['outperformers'])} signals, {len(digest['packs'])} post-ready packs.",
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": "*Busydadfinance local digest ready*"}},
            {"type": "section", "text": {"type": "mrkdwn", "text": "*Post-ready packs*\n" + "\n".join(
                f"{pack['rank']}. {pack['title']} - {pack['preview_abs']}" for pack in digest["packs"]
            )}},
            {"type": "section", "text": {"type": "mrkdwn", "text": f"Review locally: `{digest['review_page_abs']}`"}},
        ],
    }
    slack_path.write_text(json.dumps(slack, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return md_path, html_path, json_path, slack_path


def image_count(path: Path) -> int:
    exts = {".jpg", ".jpeg", ".png", ".webp"}
    return sum(1 for item in path.rglob("*") if item.suffix.lower() in exts) if path.exists() else 0


def is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def motion_files(path: Path) -> list[Path]:
    if not path.exists():
        return []
    return sorted(item for item in path.rglob("*") if item.is_file() and item.suffix.lower() in MOTION_EXTENSIONS)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate one local Busydadfinance content batch.")
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--cta-policy", choices=["all", "mixed", "none"], default="mixed")
    parser.add_argument("--hook-bank", default=rel(DEFAULT_HOOK_BANK))
    parser.add_argument("--image-bank", default=rel(DEFAULT_IMAGE_BANK))
    parser.add_argument(
        "--native-text-mode",
        choices=["stroked", "stickers", "tiktok", "tiktok-box"],
        default="tiktok-box",
        help="Text overlay treatment; Busy Dad defaults to reference-matched stepped white TikTok boxes.",
    )
    parser.add_argument("--style", choices=["native", "editorial"], default="native")
    parser.add_argument("--python", default=default_python())
    args = parser.parse_args()
    c.set_tool("busydadfinance_make_pack")

    hook_bank = resolve_repo_path(args.hook_bank, DEFAULT_HOOK_BANK)
    image_bank = resolve_repo_path(args.image_bank, DEFAULT_IMAGE_BANK)
    if not is_within(hook_bank, DEFAULT_HOOK_BANK):
        c.fail(
            f"Busy Dad Finance covers must come from {rel(DEFAULT_HOOK_BANK)}.",
            code="photo_policy",
        )
    if not is_within(image_bank, DEFAULT_IMAGE_BANK):
        c.fail(
            f"Busy Dad Finance body photos must come from {rel(DEFAULT_IMAGE_BANK)}.",
            code="photo_policy",
        )
    motion = motion_files(hook_bank) + motion_files(image_bank)
    if motion:
        c.fail(
            "Busy Dad Finance accepts static images only; remove Live Photo/video companions from approved banks.",
            code="motion_not_allowed",
            files=[rel(path) for path in motion],
        )
    hook_images = image_count(hook_bank)
    body_images = image_count(image_bank)
    total_images = hook_images + body_images
    if hook_images == 0:
        c.fail(
            "No approved back-facing dad-and-daughter cover photos found. Add reviewed static images to "
            f"{rel(DEFAULT_HOOK_BANK)}.",
            code="missing_cover_bank",
        )
    if body_images == 0:
        c.fail(
            f"No approved family-face-safe body photos found. Add reviewed static images to {rel(DEFAULT_IMAGE_BANK)}.",
            code="missing_body_bank",
        )

    trend_path, status_path, ideas_path = write_trend_files(args.date)
    spec_dir, _ = write_specs(args.date, ideas_path, args.limit, args.cta_policy)
    ready_dir = PRODUCTION_ROOT / "ready" / f"{args.date}-photo-bank"
    review_dir = PRODUCTION_ROOT / "ready" / "latest"

    render_data = run_enveloped([
        args.python,
        "tools/blob_render_carousel.py",
        "--in-dir", rel(spec_dir),
        "--out-root", rel(ready_dir),
        "--style", args.style,
        "--native-text-mode", args.native_text_mode,
        "--aspect-ratio", "3:4",
        "--text-safe-top-ratio", "0.14",
        "--hook-bank", rel(hook_bank),
        "--image-bank", rel(image_bank),
        "--require-images",
        "--cohesive-photo-sets",
        "--limit", str(args.limit),
    ])

    run_manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "date": args.date,
        "brand": "busydadfinance",
        "primary_category": "personal finance / early retirement / investing / parent money",
        "trend_report": rel(trend_path),
        "collection_status": rel(status_path),
        "ideas_file": rel(ideas_path),
        "spec_dir": rel(spec_dir),
        "ready_dir": rel(ready_dir),
        "review_dir": rel(review_dir),
        "limit": args.limit,
        "style": args.style,
        "native_text_mode": args.native_text_mode,
        "photo_policy": {
            "version": PHOTO_POLICY_VERSION,
            "covers": "back-facing-dad-and-daughter-only",
            "dad_or_daughter_visible_faces": "forbidden",
            "motion": "static-images-only",
            "selection": "prefer-one-scene-set-with-soft-fallback",
        },
        "photo_bank_images": total_images,
        "render": render_data,
    }
    review_page = write_review_page(review_dir, run_manifest)
    (review_dir / "latest-run.json").write_text(
        json.dumps(run_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    digest_md, digest_html, digest_json, slack_payload = write_digest(review_dir, run_manifest, trend_path, status_path)

    c.emit({
        "date": args.date,
        "count": render_data.get("count", 0),
        "primary_category": run_manifest["primary_category"],
        "trend_report": rel(trend_path),
        "ideas_file": rel(ideas_path),
        "spec_dir": rel(spec_dir),
        "ready_dir": rel(ready_dir),
        "review_page": rel(review_page),
        "digest_markdown": rel(digest_md),
        "digest_html": rel(digest_html),
        "digest_json": rel(digest_json),
        "slack_payload": rel(slack_payload),
        "photo_bank_images": total_images,
        "native_text_mode": args.native_text_mode,
        "batch_slides_zip": render_data.get("batch_slides_zip"),
    })


if __name__ == "__main__":
    main()
