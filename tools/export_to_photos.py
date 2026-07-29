#!/usr/bin/env python3
"""export_to_photos — import an approved carousel into macOS Photos.

The tool creates/reuses one Photos album per content type, imports naturally
sorted ``slide_XX`` images, and stores ``caption.txt`` in slide 1's Photos
description (the caption shown in the Info panel on iPhone). Slide dates are
staggered by one second so slide 1 is newest and mobile pickers keep the deck's
intended order.

Safety contract:
  * dry-run by default
  * a live import requires both ``--live`` and ``--approved``
  * a local ledger prevents accidental duplicate imports

Examples:
  python3 tools/export_to_photos.py --in-dir path/to/carousel --type running
  python3 tools/export_to_photos.py --in-dir path/to/carousel --live --approved
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO_ROOT / "workspace" / "photos-export.json"
DEFAULT_ALBUM_PREFIX = "TikTok Queue — "
LEDGER_NAME = ".photos-export.json"
SLIDE_RE = re.compile(r"^slide_(\d+)\.(png|jpe?g|heic|webp)$", re.IGNORECASE)


PHOTOS_APPLESCRIPT = r'''
on run argv
    if (count of argv) < 6 then error "Expected album, type, carousel, caption, clipboard flag, and at least one slide."

    set albumName to item 1 of argv
    set typeName to item 2 of argv
    set carouselName to item 3 of argv
    set captionText to item 4 of argv
    set copyClipboard to (item 5 of argv is "true")
    set filePaths to items 6 thru -1 of argv
    set baseDate to current date

    with timeout of 600 seconds
        tell application "Photos"
            set albumMatches to every album whose name is albumName
            if (count of albumMatches) is 0 then
                set targetAlbum to make new album named albumName
            else if (count of albumMatches) is 1 then
                set targetAlbum to item 1 of albumMatches
            else
                error "More than one Photos album is named '" & albumName & "'. Rename duplicates and retry."
            end if

            -- Import one file at a time so Photos' returned item order cannot move
            -- the post caption away from slide 1.
            set importedItems to {}
            repeat with filePath in filePaths
                set importedResult to import {POSIX file (contents of filePath)} into targetAlbum skip check duplicates true
                if (count of importedResult) is not 1 then error "Photos did not return exactly one item for " & filePath
                set end of importedItems to item 1 of importedResult
            end repeat

            set slideCount to count of importedItems
            repeat with slideIndex from 1 to slideCount
                set currentItem to item slideIndex of importedItems
                set paddedIndex to text -2 thru -1 of ("0" & (slideIndex as text))
                set name of currentItem to carouselName & " — slide " & paddedIndex & " of " & slideCount
                set keywords of currentItem to {"tiktok-queue", typeName, carouselName}
                set date of currentItem to baseDate - (slideIndex - 1)
                if slideIndex is 1 then set description of currentItem to captionText
            end repeat

            set firstItem to item 1 of importedItems
            set captionMatches to (description of firstItem is captionText)
            set resultText to "album_id=" & (id of targetAlbum) & linefeed
            set resultText to resultText & "imported_count=" & slideCount & linefeed
            set resultText to resultText & "first_item_id=" & (id of firstItem) & linefeed
            set resultText to resultText & "caption_saved=" & (captionMatches as text)
        end tell
    end timeout

    if copyClipboard then set the clipboard to captionText
    return resultText
end run
'''


def repo_relative(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


def load_config(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        c.fail(f"Cannot read Photos export config `{path}`: {exc}", code="bad_config")
    if not isinstance(payload, dict):
        c.fail("Photos export config must be a JSON object.", code="bad_config")
    mappings = payload.get("account_types", {})
    if not isinstance(mappings, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in mappings.items()
    ):
        c.fail("`account_types` must map account names to type names.", code="bad_config")
    prefix = payload.get("album_prefix", DEFAULT_ALBUM_PREFIX)
    if not isinstance(prefix, str):
        c.fail("`album_prefix` must be a string.", code="bad_config")
    return payload


def infer_account(source_dir: Path) -> str | None:
    parts = source_dir.resolve().parts
    for index, part in enumerate(parts[:-1]):
        if part == "accounts" and index + 1 < len(parts):
            return parts[index + 1]
    return None


def clean_label(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        c.fail(f"{label} cannot be empty.", code="bad_input", exit_code=2)
    if any(ord(char) < 32 for char in cleaned):
        c.fail(f"{label} cannot contain control characters.", code="bad_input", exit_code=2)
    return cleaned


def resolve_type(source_dir: Path, explicit_type: str | None, config: dict) -> tuple[str, str | None]:
    account = infer_account(source_dir)
    if explicit_type:
        return clean_label(explicit_type, "Content type"), account
    mappings = config.get("account_types", {})
    if account and account in mappings:
        return clean_label(mappings[account], "Mapped content type"), account
    if account:
        return clean_label(account, "Inferred content type"), account
    c.fail(
        "Cannot infer a content type outside `workspace/accounts/<account>/...`; pass `--type`.",
        code="bad_input",
        exit_code=2,
    )
    raise AssertionError("unreachable")


def discover_slides(source_dir: Path) -> list[Path]:
    numbered: list[tuple[int, Path]] = []
    for path in source_dir.iterdir():
        match = SLIDE_RE.match(path.name)
        if match and path.is_file():
            numbered.append((int(match.group(1)), path.resolve()))
    if not numbered:
        c.fail(f"No `slide_XX` images found in `{source_dir}`.", code="not_found")
    numbered.sort(key=lambda item: item[0])
    numbers = [number for number, _ in numbered]
    expected = list(range(1, len(numbered) + 1))
    if numbers != expected:
        c.fail(
            f"Slides must be contiguous from 1; found {numbers}, expected {expected}.",
            code="bad_input",
        )
    empty = [path.name for _, path in numbered if path.stat().st_size == 0]
    if empty:
        c.fail(f"Empty slide files: {', '.join(empty)}", code="bad_input")
    return [path for _, path in numbered]


def read_caption(source_dir: Path, caption_file: str | None, inline_caption: str | None) -> tuple[str, Path | None]:
    if inline_caption is not None:
        caption = inline_caption.strip()
        source = None
    else:
        source = resolve_path(caption_file) if caption_file else source_dir / "caption.txt"
        if not source.exists():
            c.fail(f"Caption file not found: {source}", code="not_found")
        try:
            caption = source.read_text(encoding="utf-8").strip()
        except OSError as exc:
            c.fail(f"Cannot read caption file `{source}`: {exc}", code="read_error")
    if not caption:
        c.fail("Caption is empty; slide 1 must receive a Photos caption.", code="bad_input")
    if "\x00" in caption:
        c.fail("Caption cannot contain a NUL character.", code="bad_input")
    return caption, source.resolve() if source else None


def parse_applescript_result(stdout: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in stdout.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            result[key.strip()] = value.strip()
    return result


def run_photos_import(plan: dict, caption: str, copy_caption: bool) -> dict:
    if platform.system() != "Darwin":
        c.fail("Live Photos export requires macOS.", code="unsupported_platform")
    osascript = shutil.which("osascript")
    if not osascript or not Path("/System/Applications/Photos.app").exists():
        c.fail("macOS Photos or `osascript` is unavailable.", code="missing_dependency")

    command = [
        osascript,
        "-e",
        PHOTOS_APPLESCRIPT,
        plan["album"],
        plan["type"],
        plan["carousel"],
        caption,
        "true" if copy_caption else "false",
        *plan["slide_paths_absolute"],
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=900, check=False)
    except subprocess.TimeoutExpired:
        c.fail("Photos did not finish importing within 900 seconds.", code="timeout")
    except (OSError, ValueError) as exc:
        c.fail(f"Could not launch Photos automation: {exc}", code="automation_error")
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        if "-1743" in detail or "Not authorized to send Apple events" in detail:
            c.fail(
                "macOS blocked Photos automation. Allow your terminal/Codex under "
                "System Settings → Privacy & Security → Automation, then retry.",
                code="automation_denied",
            )
        c.fail(f"Photos import failed: {detail or 'unknown osascript error'}", code="photos_error")

    result = parse_applescript_result(completed.stdout)
    try:
        imported_count = int(result.get("imported_count", ""))
    except ValueError:
        imported_count = -1
    if imported_count != plan["slide_count"] or result.get("caption_saved") != "true":
        c.fail(
            "Photos returned an incomplete verification result.",
            code="verification_failed",
            photos_result=result,
        )
    return result


def write_ledger(path: Path, plan: dict, photos_result: dict, copy_caption: bool) -> None:
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "album": plan["album"],
        "type": plan["type"],
        "account": plan["account"],
        "carousel": plan["carousel"],
        "slides": plan["slide_paths"],
        "caption_file": plan["caption_file"],
        "caption_chars": plan["caption_chars"],
        "clipboard_copied": copy_caption,
        "photos": photos_result,
    }
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        c.fail(
            f"Photos import succeeded, but the local ledger could not be written: {exc}",
            code="ledger_write_failed",
            photos_result=photos_result,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import an approved carousel into a type-specific macOS Photos album."
    )
    parser.add_argument("--in-dir", required=True, help="Directory containing slide_XX images and caption.txt.")
    parser.add_argument("--type", help="Content type, e.g. `blob/adhd` or `running`; inferred from config/account by default.")
    parser.add_argument("--album", help="Exact Photos album name; overrides the configured prefix and type.")
    parser.add_argument("--carousel-name", help="Photos title prefix; defaults to the input directory name.")
    parser.add_argument("--caption-file", help="Caption text file; defaults to <in-dir>/caption.txt.")
    parser.add_argument("--caption", help="Inline caption instead of a caption file.")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="JSON config with album_prefix and account_types.")
    parser.add_argument("--no-clipboard", action="store_true", help="Do not also copy the caption for Universal Clipboard.")
    parser.add_argument("--allow-duplicate", action="store_true", help="Import again even if the local export ledger exists.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Validate and print the import plan without opening Photos (default).")
    mode.add_argument("--live", action="store_true", help="Actually import into Photos.")
    parser.add_argument("--approved", action="store_true", help="Confirm the carousel passed visual review; required with --live.")
    return parser


def main() -> None:
    c.set_tool("export_to_photos")
    parser = build_parser()
    args = parser.parse_args()
    if args.caption_file and args.caption is not None:
        c.fail("Use only one of `--caption-file` or `--caption`.", code="bad_input", exit_code=2)
    if args.live and not args.approved:
        c.fail("Live export requires `--approved` after visual review.", code="approval_required", exit_code=2)

    source_dir = resolve_path(args.in_dir).resolve()
    if not source_dir.is_dir():
        c.fail(f"Carousel directory not found: {source_dir}", code="not_found")
    config_path = resolve_path(args.config).resolve()
    config = load_config(config_path)
    content_type, account = resolve_type(source_dir, args.type, config)
    album_prefix = config.get("album_prefix", DEFAULT_ALBUM_PREFIX)
    album = clean_label(args.album or f"{album_prefix}{content_type}", "Album name")
    carousel = clean_label(args.carousel_name or source_dir.name, "Carousel name")
    slides = discover_slides(source_dir)
    caption, caption_path = read_caption(source_dir, args.caption_file, args.caption)
    ledger = source_dir / LEDGER_NAME

    if args.live and ledger.exists() and not args.allow_duplicate:
        c.fail(
            f"This carousel already has an export ledger at `{ledger}`. "
            "Use `--allow-duplicate` only if another Photos copy is intentional.",
            code="already_exported",
        )

    plan = {
        "dry_run": not args.live,
        "source_dir": repo_relative(source_dir),
        "account": account,
        "type": content_type,
        "album": album,
        "carousel": carousel,
        "slide_count": len(slides),
        "slide_paths": [repo_relative(path) for path in slides],
        "slide_paths_absolute": [str(path) for path in slides],
        "caption_file": repo_relative(caption_path) if caption_path else None,
        "caption_chars": len(caption),
        "caption_destination": "description of slide_01 in Photos",
        "clipboard_copied": not args.no_clipboard,
        "ledger": repo_relative(ledger),
    }

    if not args.live:
        plan.pop("slide_paths_absolute")
        c.emit(plan)

    photos_result = run_photos_import(plan, caption, copy_caption=not args.no_clipboard)
    write_ledger(ledger, plan, photos_result, copy_caption=not args.no_clipboard)
    plan.pop("slide_paths_absolute")
    plan.update({"dry_run": False, "imported": True, "photos": photos_result})
    c.emit(plan)


if __name__ == "__main__":
    main()
