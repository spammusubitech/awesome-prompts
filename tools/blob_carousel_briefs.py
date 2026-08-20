#!/usr/bin/env python3
"""blob_carousel_briefs - turn Blob trend ideas into carousel production briefs.

This is intentionally deterministic and offline-friendly. Trendwatch decides
what is worth posting; this wrapper pours the latest ideas into Blob's faceless
self-improvement carousel structure and writes both markdown and JSON specs.

Usage:
  python3 tools/blob_carousel_briefs.py
  python3 tools/blob_carousel_briefs.py --ideas-file workspace/accounts/blob/trendwatch/ideas/2026-07-05.md --limit 5
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import _common as c
import content_manifest as cm


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ACCOUNT_ROOT = REPO_ROOT / "workspace" / "accounts" / "blob"
DEFAULT_IDEAS_DIR = DEFAULT_ACCOUNT_ROOT / "trendwatch" / "ideas"
DEFAULT_OUT_ROOT = DEFAULT_ACCOUNT_ROOT / "production" / "carousels"
DEFAULT_STYLE_GUIDE = DEFAULT_ACCOUNT_ROOT / "production" / "style-guide.md"


@dataclass
class Idea:
    number: int
    title: str
    body: str
    fields: dict[str, str]


def slugify(value: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = value.strip("-")
    return value[:72] or "carousel"


def strip_outer_quotes(value: str) -> str:
    value = value.strip()
    while len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1].strip()
    return value


def latest_markdown(directory: Path) -> Path:
    files = sorted(directory.glob("*.md"))
    if not files:
        c.fail(f"No idea files found in {directory}", code="not_found")
    return files[-1]


def parse_fields(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    pattern = re.compile(r"^- \*\*(.+?)\*\*: ?(.*)$", re.MULTILINE)
    matches = list(pattern.finditer(body))
    for i, match in enumerate(matches):
        key = match.group(1).strip().lower()
        value_start = match.end(2)
        value = match.group(2).strip()
        next_start = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        continuation = body[value_start:next_start].strip()
        if continuation:
            value = (value + "\n" + continuation).strip()
        fields[key] = value
    return fields


def parse_ideas(markdown: str) -> list[Idea]:
    heading = re.compile(r"^### Idea\s+(\d+)\s+[-\u2013\u2014]\s+(.+?)\s*$", re.MULTILINE)
    matches = list(heading.finditer(markdown))
    ideas: list[Idea] = []
    for i, match in enumerate(matches):
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown)
        body = markdown[start:end].strip()
        ideas.append(Idea(
            number=int(match.group(1)),
            title=match.group(2).strip(),
            body=body,
            fields=parse_fields(body),
        ))
    if not ideas:
        c.fail("No `### Idea N - Title` sections found in the idea file.", code="bad_input")
    return ideas


def first_sentence(value: str, fallback: str) -> str:
    if not value:
        return fallback
    line = value.strip().splitlines()[0].strip()
    return strip_outer_quotes(line.rstrip(".")) if line else fallback


def theme_for(idea: Idea) -> str:
    haystack = " ".join([
        idea.title,
        idea.fields.get("target theme", ""),
        idea.fields.get("hook (0-5s)", ""),
    ]).lower()
    checks = [
        ("replacements", ("instead of scrolling", "replacement", "brain is fried", "dopamine")),
        ("night-reset", ("night", "bed", "bedtime", "after 9")),
        ("friction", ("discipline", "harder", "friction", "willpower", "automatic")),
        ("wakeup", ("stealing", "screen time", "doomscroll", "scroll like", "phone is one")),
        ("tool-list", ("apps every", "tools", "stack")),
        ("anti-robot", ("productivity robot", "realistic reset", "get your life together")),
    ]
    for theme, keywords in checks:
        if any(keyword in haystack for keyword in keywords):
            return theme
    return "habits"


def body_slides(theme: str) -> list[tuple[str, str]]:
    """Return slide headline/body pairs for slides 2-6."""
    library: dict[str, list[tuple[str, str]]] = {
        "replacements": [
            ("Do not negotiate with the feed", "Pick a tiny next action before your phone picks for you."),
            ("Move your body for 10 minutes", "A walk, stretch, shower, or cleanup resets the loop faster than another swipe."),
            ("Choose low-effort progress", "Read two pages. Wash the cup. Write the messy list. Start smaller than your ego wants."),
            ("Make rest actual rest", "If you are tired, scrolling is not recovery. It is stimulation with a receipt."),
            ("Pre-decide your escape hatch", "Keep a short replacement list visible before the craving hits."),
        ],
        "night-reset": [
            ("Your night routine starts early", "Do not wait until you are exhausted to make a disciplined choice."),
            ("Set the cutoff before the slump", "Pick the hour when problem apps stop being easy to open."),
            ("Move the phone out of reach", "Across the room beats beside the pillow. Distance is a feature."),
            ("Replace the last scroll", "Book, journal, stretch, tidy, prep tomorrow. Boring is the point."),
            ("Protect the morning too", "The way you end the night decides how your first hour feels."),
        ],
        "friction": [
            ("Willpower is not the system", "If the bad habit is one tap away, you built a trap and called it discipline."),
            ("Add a speed bump", "Delay, block, hide, log out, or require a small task before the app opens."),
            ("Make the good choice visible", "Put the book, shoes, journal, or task where the phone usually wins."),
            ("Shrink the decision window", "Schedule blocks before the craving starts. Future-you needs fewer debates."),
            ("Use tools without worshiping tools", "The point is not the app. The point is interrupting autopilot."),
        ],
        "wakeup": [
            ("It steals your first thought", "You wake up and hand your attention to strangers before yourself."),
            ("It trains escape as a reflex", "The second things feel boring, hard, or quiet, the feed becomes the exit."),
            ("It makes time feel cheap", "Ten minutes here, twenty there, then the day has a hole in it."),
            ("It leaves an attention hangover", "You are not lazy. You are overstimulated and under-directed."),
            ("Fix one window first", "Protect morning, work blocks, or bedtime before trying to fix your entire life."),
        ],
        "tool-list": [
            ("One tool for blocking", "Use a blocker for the apps that keep eating your best hours."),
            ("One tool for planning", "Keep the day visible so your phone is not the default plan."),
            ("One tool for capture", "Write the thought down before it turns into a 40-minute detour."),
            ("One tool for recovery", "Music, walking, reading, or breathwork beats fake rest from the feed."),
            ("Keep the stack boring", "If it needs a tutorial marathon, it is probably another distraction."),
        ],
        "anti-robot": [
            ("You do not need a perfect routine", "You need a few repeatable choices that make tomorrow less chaotic."),
            ("Start with the obvious leak", "If your phone owns every transition, fix that before buying another planner."),
            ("Make the reset physical", "Clean the desk. Fill the bottle. Put the shoes by the door. Move the phone."),
            ("Keep one promise today", "One protected hour is better than a fantasy version of your life."),
            ("Let boring work", "The life you want is built by fewer dramatic escapes and more quiet repeats."),
        ],
        "habits": [
            ("Checking before choosing", "Opening your phone before choosing your next action hands the day away."),
            ("Keeping the trap one tap away", "If the app is easy to open, you will open it when you are tired."),
            ("Calling stimulation rest", "Scrolling can feel like a break while quietly making you more scattered."),
            ("Avoiding the tiny first step", "Most stuck days need one small action, not a full identity makeover."),
            ("Letting nights leak", "The last hour of the day is where tomorrow's energy gets quietly stolen."),
        ],
    }
    return library[theme]


def visual_for(theme: str, slide_number: int) -> str:
    visuals: dict[str, list[str]] = {
        "replacements": [
            "Faceless flat lay: phone face-down, walking shoes, water bottle, soft morning light.",
            "Cropped hand tying shoes by the door; no face visible.",
            "Journal, coffee, and a short handwritten list on a clean desk.",
            "Folded laundry or tidy kitchen counter as a low-effort reset cue.",
            "Book, lamp, and phone outside the main focal area.",
            "Minimal checklist beside a locked phone.",
            "Phone face-down next to Blob app screen mockup, subtle and small.",
        ],
        "night-reset": [
            "Moody bedside table, warm lamp, book, water glass, phone across the room.",
            "Faceless bedroom reset with blanket, journal, and dim warm light.",
            "Phone charging away from bed; crop out face and body.",
            "Close-up of book and pen, soft shadows.",
            "Tomorrow's clothes or bag prepared by the door.",
            "Alarm clock and phone out of reach.",
            "Subtle Blob blocking screen on phone, no mascot emphasis.",
        ],
        "friction": [
            "Clean desk with phone placed out of reach and laptop ready for deep work.",
            "Phone behind a notebook or across the room, visual distance emphasized.",
            "Close-up of app blocker / timer concept without too much UI detail.",
            "Cropped hands placing phone in drawer.",
            "Notebook page titled 'work block' with phone face-down.",
            "Minimal lock screen / timer visual.",
            "Blob friction CTA with math-gate mention, polished and restrained.",
        ],
        "wakeup": [
            "Morning light over a desk; phone sitting on top of a planner.",
            "Dim room with phone glow on bed, no person visible.",
            "Coffee and unopened laptop, phone stealing the foreground.",
            "Crumpled to-do list under phone.",
            "Faceless silhouette from behind near window, phone lowered.",
            "Phone face-down beside a clean reset checklist.",
            "Small Blob mention beside phone; utilitarian, not cute.",
        ],
        "tool-list": [
            "Clean desk grid with phone, notebook, calendar, and laptop.",
            "Minimal phone home screen mockup with focus tools blurred or abstracted.",
            "Planner and pen in neutral light.",
            "Notes app / capture notebook close-up.",
            "Walking shoes and headphones by the door.",
            "Organized workspace with only essential tools visible.",
            "Blob as one tool in a simple focus stack.",
        ],
        "anti-robot": [
            "Messy-to-clean desk reset, no face, natural light.",
            "Coffee, notebook, laptop, and phone off to the side.",
            "Cropped hands clearing a desk or making bed.",
            "Water bottle and walking shoes as grounded reset cues.",
            "Single task written on paper.",
            "Calm room with phone away from the center.",
            "Blob CTA as a small practical fix, not a full lifestyle identity.",
        ],
        "habits": [
            "Phone face-down beside half-finished journal and coffee.",
            "Cropped hand reaching for phone, stopped by notebook in foreground.",
            "Laptop open, phone one tap away, clean high-contrast composition.",
            "Sofa or bed with phone and unread book.",
            "Desk reset with timer and closed social app folder.",
            "Nightstand showing the phone moved away from pillow.",
            "Subtle Blob end-card over a clean desk/phone image.",
        ],
    }
    return visuals[theme][slide_number - 1]


def build_spec(idea: Idea, source_file: Path, out_date: str, cta_enabled: bool = True) -> dict:
    theme = theme_for(idea)
    hook = first_sentence(idea.fields.get("hook (0-5s)", ""), idea.title)
    source = first_sentence(idea.fields.get("source pattern", ""), "Trendwatch seed idea")
    target = first_sentence(idea.fields.get("target theme", ""), theme)
    cta = first_sentence(
        idea.fields.get("cta", ""),
        "If you need help making scrolling harder, use Blob.",
    )
    cover_text = hook.rstrip(".")
    middle = body_slides(theme)

    slides = [{
        "slide": 1,
        "role": "cover",
        "text": cover_text,
        "visual_direction": visual_for(theme, 1),
        "design_notes": "Large type, high contrast, no face, no mascot-led art.",
    }]
    for idx, (headline, body) in enumerate(middle, start=2):
        slides.append({
            "slide": idx,
            "role": "body",
            "headline": headline,
            "text": body,
            "visual_direction": visual_for(theme, idx),
            "design_notes": "Keep type short and editorial; image should feel like a real lifestyle detail.",
        })
    slides.append({
        "slide": 7,
        "role": "cta",
        "headline": "Make scrolling harder" if cta_enabled else "Make the next choice easier",
        "text": cta if cta_enabled else "Save this for the next time your phone starts making choices for you.",
        "visual_direction": visual_for(theme, 7),
        "design_notes": (
            "Soft utility plug. Blob is the practical tool, not the whole story."
            if cta_enabled else
            "No app CTA on this post. Let it earn organic traction and saves."
        ),
    })

    spec = {
        "schema_version": "1.1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_idea_file": str(source_file.relative_to(REPO_ROOT)),
        "idea_number": idea.number,
        "title": idea.title,
        "target_theme": target,
        "reference_trend_or_source": source,
        "format": "7-slide mixed UGC carousel",
        "platforms": ["TikTok carousel", "Instagram carousel/Reels"],
        "cover_text": cover_text,
        "final_cta": cta if cta_enabled else "No app CTA on this post.",
        "blob_plug": (
            "Blob appears on the final slide as a friction tool for problem apps."
            if cta_enabled else
            "No Blob CTA in this version; this is an organic trust-building post."
        ),
        "faceless_image_notes": [
            "Use exactly one face-visible owned/generated photo, and only for slide 1/title.",
            "Choose hook and body banks by topic: exercise carousels use running/gym scenery; focus/routine carousels use desk, bed, cafe, commute, and phone-detail imagery.",
            "Slides 2-7 should mostly use no-person/no-face objects, desks, rooms, scenery, routines, and exercise gear.",
            "One or two face-hidden photos may appear after slide 1, but the majority of body slides should remain no-person/no-face.",
            "Aesthetic but grounded: clean light, soft neutrals, black/gray contrast, muted green/blue accents.",
            "Avoid mascot-heavy, cartoon-heavy, glossy AI influencer, or cheesy stock imagery.",
        ],
        "slides": slides,
        "caption": (
            f"{cover_text}\n\n"
            "Save this for the next time your phone starts making choices for you.\n\n"
            + (
                "Blob helps you add friction before opening the apps you keep losing time to."
                if cta_enabled else
                "Protect your attention before the feed gets a vote."
            )
        ),
        "notes": {
            "sound": idea.fields.get("sound", "Trending sound TBD - check day-of-posting."),
            "production_difficulty": idea.fields.get("production difficulty", "easy"),
            "test_variants": idea.fields.get("test variants", ""),
            "out_date": out_date,
            "cta_enabled": cta_enabled,
        },
    }
    spec["source_urls"] = cm.extract_source_urls(spec)
    spec["angle_tags"] = [theme]
    spec["content_id"], spec["experiment_id"] = cm.content_identity(spec, "blob", idea.title)
    return spec


def spec_to_markdown(spec: dict) -> str:
    lines = [
        f"# {spec['title']}",
        "",
        f"- **Source idea**: Idea {spec['idea_number']} from `{spec['source_idea_file']}`",
        f"- **Target theme**: {spec['target_theme']}",
        f"- **Reference trend/source**: {spec['reference_trend_or_source']}",
        f"- **Format**: {spec['format']}",
        f"- **Cover text**: {spec['cover_text']}",
        f"- **Final CTA**: {spec['final_cta']}",
        f"- **Blob plug**: {spec['blob_plug']}",
        "",
        "## Slides",
        "",
    ]
    for slide in spec["slides"]:
        text = slide.get("headline") or slide["text"]
        body = slide.get("text") if slide.get("headline") else ""
        role = "CTA" if slide["role"] == "cta" else slide["role"].title()
        lines.extend([
            f"### Slide {slide['slide']} - {role}",
            f"- **Text**: {text}",
        ])
        if body and body != text:
            lines.append(f"- **Body**: {body}")
        lines.extend([
            f"- **Visual direction**: {slide['visual_direction']}",
            f"- **Design notes**: {slide['design_notes']}",
            "",
        ])
    lines.extend([
        "## Caption",
        "",
        spec["caption"],
        "",
        "## Image Selection Notes",
        "",
    ])
    for note in spec["faceless_image_notes"]:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def write_index(specs: list[dict], out_dir: Path) -> None:
    lines = [
        f"# Blob Carousel Batch - {out_dir.name}",
        "",
        "Generated production-ready carousel briefs.",
        "",
    ]
    for spec in specs:
        slug = slugify(f"{spec['idea_number']}-{spec['title']}")
        lines.append(f"- [Idea {spec['idea_number']}: {spec['title']}]({slug}.md)")
    lines.append("")
    (out_dir / "index.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Blob carousel briefs from trend ideas.")
    parser.add_argument("--ideas-file", help="Markdown ideas file. Defaults to latest Blob ideas file.")
    parser.add_argument("--out-dir", help="Output directory. Defaults to carousels/YYYY-MM-DD.")
    parser.add_argument("--style-guide", default=str(DEFAULT_STYLE_GUIDE), help="Style guide path recorded in manifest.")
    parser.add_argument("--limit", type=int, default=5, help="Number of ideas to turn into briefs.")
    parser.add_argument("--date", default=date.today().isoformat(), help="Batch date for default output path.")
    parser.add_argument(
        "--cta-policy",
        choices=["all", "mixed", "none"],
        default="mixed",
        help="Whether generated specs include a Blob CTA. mixed = every other post.",
    )
    args = parser.parse_args()
    c.set_tool("blob_carousel_briefs")

    ideas_file = Path(args.ideas_file) if args.ideas_file else latest_markdown(DEFAULT_IDEAS_DIR)
    if not ideas_file.is_absolute():
        ideas_file = REPO_ROOT / ideas_file
    if not ideas_file.exists():
        c.fail(f"Ideas file not found: {ideas_file}", code="not_found")

    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_OUT_ROOT / args.date
    if not out_dir.is_absolute():
        out_dir = REPO_ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    text = ideas_file.read_text(encoding="utf-8")
    ideas = parse_ideas(text)[: args.limit]
    specs = []
    for idx, idea in enumerate(ideas):
        cta_enabled = args.cta_policy == "all" or (
            args.cta_policy == "mixed" and idx % 2 == 0
        )
        specs.append(build_spec(idea, ideas_file, args.date, cta_enabled=cta_enabled))

    written = []
    for spec in specs:
        slug = slugify(f"{spec['idea_number']}-{spec['title']}")
        json_path = out_dir / f"{slug}.json"
        md_path = out_dir / f"{slug}.md"
        json_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        md_path.write_text(spec_to_markdown(spec), encoding="utf-8")
        written.append({
            "idea_number": spec["idea_number"],
            "title": spec["title"],
            "markdown": str(md_path.relative_to(REPO_ROOT)),
            "json": str(json_path.relative_to(REPO_ROOT)),
        })

    write_index(specs, out_dir)
    manifest = {
        "batch_date": args.date,
        "ideas_file": str(ideas_file.relative_to(REPO_ROOT)),
        "style_guide": str(Path(args.style_guide)),
        "output_dir": str(out_dir.relative_to(REPO_ROOT)),
        "count": len(written),
        "files": written,
    }
    (out_dir / "batch-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    c.emit(manifest)


if __name__ == "__main__":
    main()
