#!/usr/bin/env python3
"""Review-plan and promote a Busy Dad Finance phone-photo intake.

The command is dry-run by default. With ``--apply`` it moves lifestyle stills
into cohesive date/location scene sets, quarantines face-review candidates,
and converts approved multi-image HEIC primary frames through macOS ImageIO
before moving the originals into the non-rendering raw archive.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import _common as c

try:
    from PIL import Image
except ImportError:
    c.fail("Missing dependency 'Pillow'. Install with: pip install Pillow", code="missing_dependency")


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BANK = REPO_ROOT / "workspace" / "accounts" / "busydadfinance" / "production" / "photo-banks"


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        c.fail(f"Required review artifact not found: {path}", code="not_found")
    except json.JSONDecodeError as exc:
        c.fail(f"Invalid JSON in {path}: {exc}", code="bad_input")


def slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return value or "image"


def capture_time(record: dict) -> datetime:
    captured = datetime.fromisoformat(record["capture_at"].replace("Z", "+00:00"))
    return captured if captured.tzinfo else captured.replace(tzinfo=timezone.utc)


def location_for(gps: list[float] | None) -> str | None:
    if not gps:
        return None
    lat, lon = gps
    rules = [
        (32.0 <= lat <= 34.5 and -119.2 <= lon <= -115.4, "southern-california"),
        (36.6 <= lat <= 38.6 and -123.6 <= lon <= -121.0, "san-francisco-bay-area"),
        (40.3 <= lat <= 41.2 and -74.6 <= lon <= -73.3, "new-york-city"),
        (41.5 <= lat <= 42.3 and -88.2 <= lon <= -87.2, "chicago"),
        (51.0 <= lat <= 52.0 and -0.7 <= lon <= 0.4, "london"),
        (45.1 <= lat <= 45.8 and 12.0 <= lon <= 12.8, "venice"),
        (40.0 <= lat <= 41.2 and 13.8 <= lon <= 15.3, "amalfi-coast"),
        (41.5 <= lat <= 42.2 and 12.0 <= lon <= 13.0, "rome"),
        (43.0 <= lat <= 44.2 and -80.5 <= lon <= -78.5, "toronto-and-niagara"),
        (52.0 <= lat <= 53.0 and 13.0 <= lon <= 14.0, "berlin"),
        (47.8 <= lat <= 48.6 and 15.8 <= lon <= 16.8, "vienna"),
        (50.5 <= lat <= 53.2 and -118.8 <= lon <= -114.3, "canadian-rockies"),
        (21.7 <= lat <= 22.7 and 113.5 <= lon <= 114.6, "hong-kong"),
        (24.5 <= lat <= 25.6 and 120.8 <= lon <= 122.1, "taipei"),
        (39.0 <= lat <= 40.6 and 115.5 <= lon <= 117.1, "beijing"),
        (30.6 <= lat <= 31.8 and 120.8 <= lon <= 122.0, "shanghai"),
        (28.7 <= lat <= 30.0 and 109.8 <= lon <= 111.2, "zhangjiajie"),
        (27.4 <= lat <= 28.5 and 109.0 <= lon <= 110.5, "fenghuang-hunan"),
        (27.7 <= lat <= 29.0 and 112.4 <= lon <= 113.8, "changsha"),
        (30.0 <= lat <= 31.3 and 113.7 <= lon <= 114.9, "wuhan"),
        (35.2 <= lat <= 36.1 and 139.1 <= lon <= 140.2, "tokyo"),
        (35.0 <= lat <= 36.1 and 138.2 <= lon <= 139.2, "mount-fuji"),
        (34.2 <= lat <= 35.3 and 134.8 <= lon <= 136.2, "osaka-and-kyoto"),
        (36.0 <= lat <= 37.2 and 136.0 <= lon <= 137.4, "kanazawa"),
        (38.3 <= lat <= 39.2 and -9.7 <= lon <= -8.7, "lisbon"),
        (32.7 <= lat <= 33.8 and -112.8 <= lon <= -111.3, "phoenix"),
        (31.8 <= lat <= 32.9 and -111.4 <= lon <= -110.2, "tucson"),
        (35.7 <= lat <= 36.8 and -115.2 <= lon <= -113.8, "las-vegas"),
        (36.7 <= lat <= 37.8 and -113.7 <= lon <= -112.3, "southern-utah"),
        (45.5 <= lat <= 47.0 and 9.8 <= lon <= 11.5, "italian-alps"),
    ]
    for matches, name in rules:
        if matches:
            return name
    return f"location-{lat:.1f}-{lon:.1f}".replace("-", "m", 1) if lat < 0 else f"location-{lat:.1f}-{lon:.1f}"


def destinations_for_lifestyle(records: list[dict], face_names: set[str], approved_root: Path, face_root: Path) -> dict[str, dict]:
    location_by_name = {record["filename"]: location_for(record.get("gps")) for record in records}
    locations_by_date: dict[str, list[str]] = defaultdict(list)
    for record in records:
        location = location_by_name[record["filename"]]
        if location:
            locations_by_date[capture_time(record).date().isoformat()].append(location)

    dominant_by_date = {
        date: Counter(locations).most_common(1)[0][0]
        for date, locations in locations_by_date.items()
    }
    decisions: dict[str, dict] = {}
    for record in records:
        filename = record["filename"]
        source = Path(record["source"])
        if filename in face_names:
            decisions[filename] = {
                "kind": "lifestyle-face-review",
                "source": source,
                "destination": face_root / filename,
                "capture_at": record["capture_at"],
            }
            continue
        date = capture_time(record).date().isoformat()
        location = location_by_name[filename] or dominant_by_date.get(date) or "everyday"
        theme = "ordinary" if location in {"southern-california", "everyday"} else "travel"
        # A city/region is itself a cohesive ambience. Travel sets can span
        # nearby days in one trip, while ordinary local life stays date-bound
        # so grocery, park, library, and errand shoots are not blended broadly.
        scene_set = (
            f"{date[:4]}-{location}"
            if theme == "travel"
            else f"{date}-{location}"
        )
        decisions[filename] = {
            "kind": "lifestyle-approved",
            "source": source,
            "destination": approved_root / theme / scene_set / filename,
            "capture_at": record["capture_at"],
            "theme": theme,
            "scene_set": scene_set,
            "location": location,
        }
    return decisions


def unique_cover_jpeg_name(filename: str) -> str:
    stem = slug(Path(filename).stem)
    digest = hashlib.sha256(filename.encode("utf-8")).hexdigest()[:8]
    return f"{stem}-{digest}.jpg"


def destinations_for_covers(
    records: list[dict],
    rejected: dict[str, dict],
    lifestyle: dict[str, dict],
    hook_root: Path,
    reject_root: Path,
    raw_root: Path,
) -> dict[str, dict]:
    approved_body_by_date: dict[str, list[dict]] = defaultdict(list)
    for decision in lifestyle.values():
        if decision["kind"] == "lifestyle-approved":
            approved_body_by_date[capture_time(decision).date().isoformat()].append(decision)

    decisions: dict[str, dict] = {}
    for record in records:
        filename = record["filename"]
        source = Path(record["source"])
        if filename in rejected:
            decisions[filename] = {
                "kind": "cover-rejected",
                "source": source,
                "destination": reject_root / filename,
                "reason": rejected[filename]["reason"],
                "capture_at": record["capture_at"],
            }
            continue

        captured = capture_time(record)
        date = captured.date().isoformat()
        body_candidates = approved_body_by_date.get(date, [])
        if body_candidates:
            match = min(body_candidates, key=lambda item: abs((capture_time(item) - captured).total_seconds()))
            scene_set = match["scene_set"]
        else:
            scene_set = f"{date}-cover-only"
        decisions[filename] = {
            "kind": "cover-approved",
            "source": source,
            "destination": hook_root / scene_set / unique_cover_jpeg_name(filename),
            "raw_destination": raw_root / filename,
            "capture_at": record["capture_at"],
            "scene_set": scene_set,
        }
    return decisions


def ensure_unique_destinations(decisions: list[dict]) -> None:
    seen: dict[Path, str] = {}
    for decision in decisions:
        for key in ("destination", "raw_destination"):
            target = decision.get(key)
            if not target:
                continue
            target = Path(target)
            if target in seen:
                c.fail(f"Destination collision: {target} ({seen[target]} and {decision['source']})", code="collision")
            seen[target] = str(decision["source"])


def move_file(source: Path, destination: Path) -> None:
    if not source.exists() and destination.is_file():
        return
    if not source.is_file():
        c.fail(f"Source file disappeared during intake: {source}", code="not_found")
    if destination.exists():
        c.fail(f"Refusing to overwrite existing intake file: {destination}", code="collision")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(destination))


def primary_frame_binary() -> Path:
    source = Path(__file__).with_name("photo_primary_frame.swift")
    binary = Path("/tmp/photo_primary_frame")
    if binary.is_file() and binary.stat().st_mtime >= source.stat().st_mtime:
        return binary
    env = dict(os.environ)
    env["CLANG_MODULE_CACHE_PATH"] = "/tmp/bdf-clang-cache"
    env["SWIFT_MODULE_CACHE_PATH"] = "/tmp/bdf-swift-cache"
    proc = subprocess.run(
        ["swiftc", str(source), "-o", str(binary)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    if proc.returncode != 0 or not binary.is_file():
        c.fail(proc.stderr.strip() or proc.stdout.strip() or "Could not compile primary-frame decoder", code="compile_failed")
    return binary


def convert_cover_batch(decisions: list[dict]) -> None:
    pending: list[dict] = []
    for decision in decisions:
        source = Path(decision["source"])
        destination = Path(decision["destination"])
        raw_destination = Path(decision["raw_destination"])
        if not source.exists() and destination.is_file() and raw_destination.is_file():
            continue
        if source.is_file() and destination.is_file() and not raw_destination.exists():
            with Image.open(destination) as check:
                check.verify()
            raw_destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(raw_destination))
            continue
        if source.is_file() and not destination.exists() and not raw_destination.exists():
            pending.append(decision)
            continue
        c.fail(f"Inconsistent resumable cover state for {source.name}", code="bad_state")

    already_complete = len(decisions) - len(pending)
    if already_complete:
        c.log(f"Resuming after {already_complete}/{len(decisions)} completed covers")
    if pending:
        jobs = [
            {"source": str(item["source"]), "destination": str(item["destination"])}
            for item in pending
        ]
        manifest_path = Path("/tmp/bdf-primary-frame-jobs.json")
        manifest_path.write_text(json.dumps(jobs), encoding="utf-8")
        proc = subprocess.run(
            [str(primary_frame_binary()), "--manifest", str(manifest_path), "--max-pixel-size", "2048", "--quality", "0.94"],
            stdout=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            c.fail(proc.stdout.strip() or "Primary-frame cover conversion failed", code="decode_failed")
    for index, decision in enumerate(pending, start=already_complete + 1):
        source = Path(decision["source"])
        destination = Path(decision["destination"])
        raw_destination = Path(decision["raw_destination"])
        with Image.open(destination) as check:
            check.verify()
        raw_destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(raw_destination))
        if index % 25 == 0 or index == len(decisions):
            c.log(f"Validated and archived {index}/{len(decisions)} approved covers")


def serialize(decision: dict) -> dict:
    return {key: str(value) if isinstance(value, Path) else value for key, value in decision.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank-root", default=str(DEFAULT_BANK))
    parser.add_argument("--date", required=True)
    parser.add_argument("--apply", action="store_true", help="Move/quarantine files and convert approved covers.")
    args = parser.parse_args()
    c.set_tool("busydadfinance_photo_intake")

    bank = Path(args.bank_root).resolve()
    review = bank / "review" / args.date
    covers_inventory = load_json(review / "covers" / "review-inventory.json")
    lifestyle_inventory = load_json(review / "lifestyle" / "review-inventory.json")
    lifestyle_audit = load_json(review / "lifestyle-face-audit.json")
    cover_review = load_json(review / "cover-decisions.json")
    rejected = {item["filename"]: item for item in cover_review["rejected"]}
    face_names = {
        Path(item["path"]).name
        for item in lifestyle_audit["results"]
        if item.get("face_count", 0) > 0 or item.get("error")
    }

    lifestyle = destinations_for_lifestyle(
        lifestyle_inventory["images"],
        face_names,
        bank / "lifestyle" / "approved",
        bank / "quarantine" / "face-review" / f"{args.date}-lifestyle",
    )
    covers = destinations_for_covers(
        covers_inventory["images"],
        rejected,
        lifestyle,
        bank / "hooks" / "back-facing-dad-and-daughter",
        bank / "quarantine" / "cover-policy" / f"{args.date}-covers",
        bank / "archive" / "raw-heic" / f"{args.date}-covers",
    )
    decisions = [*lifestyle.values(), *covers.values()]
    ensure_unique_destinations(decisions)
    counts = Counter(item["kind"] for item in decisions)
    scene_counts = Counter(
        item["scene_set"] for item in lifestyle.values()
        if item["kind"] == "lifestyle-approved"
    )

    if args.apply:
        for decision in lifestyle.values():
            move_file(Path(decision["source"]), Path(decision["destination"]))
        c.log(f"Moved {len(lifestyle)} lifestyle stills into approved or review roots")
        rejected_covers = [item for item in covers.values() if item["kind"] == "cover-rejected"]
        for decision in rejected_covers:
            move_file(Path(decision["source"]), Path(decision["destination"]))
        approved_covers = [item for item in covers.values() if item["kind"] == "cover-approved"]
        convert_cover_batch(approved_covers)

    manifest_path = review / ("intake-manifest.json" if args.apply else "intake-plan.json")
    manifest = {
        "date": args.date,
        "applied": args.apply,
        "policy": "busy-dad-private-static-scenes-v1",
        "counts": dict(sorted(counts.items())),
        "approved_scene_sets": dict(sorted(scene_counts.items())),
        "decisions": [serialize(item) for item in decisions],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    c.emit({
        "applied": args.apply,
        "manifest": str(manifest_path),
        "counts": dict(sorted(counts.items())),
        "approved_scene_sets": len(scene_counts),
        "small_scene_sets": sum(1 for count in scene_counts.values() if count < 6),
    })


if __name__ == "__main__":
    main()
