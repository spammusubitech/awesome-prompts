#!/usr/bin/env python3
"""Build labeled, chronological contact sheets for private photo-bank review."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import _common as c

try:
    from PIL import ExifTags, Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    c.fail("Missing dependency 'Pillow'. Install with: pip install Pillow", code="missing_dependency")


STATIC_EXTENSIONS = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".webp"}


def image_files(root: Path) -> list[Path]:
    return sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in STATIC_EXTENSIONS
    )


def thumb_name(index: int, source: Path) -> str:
    digest = hashlib.sha256(str(source).encode("utf-8")).hexdigest()[:8]
    return f"{index:05d}-{source.stem[:48]}-{digest}.jpg"


def make_sips_thumb(source: Path, target: Path, max_size: int) -> None:
    if target.is_file() and target.stat().st_size > 0:
        return
    proc = subprocess.run(
        ["sips", "-Z", str(max_size), "-s", "format", "jpeg", str(source), "--out", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not target.is_file():
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "sips failed")


def make_quicklook_thumbs(sources: list[Path], thumbs_dir: Path, max_size: int, chunk_size: int = 200) -> tuple[list[Path], list[dict]]:
    """Use the primary-image Quick Look path required by spatial/multi-image HEIC."""
    targets = [thumbs_dir / f"{source.name}.png" for source in sources]
    failures: list[dict] = []
    for start in range(0, len(sources), chunk_size):
        chunk = sources[start:start + chunk_size]
        proc = subprocess.run(
            ["qlmanage", "-t", "-s", str(max_size), "-o", str(thumbs_dir), *(str(path) for path in chunk)],
            capture_output=True,
            text=True,
            check=False,
        )
        for source in chunk:
            target = thumbs_dir / f"{source.name}.png"
            if proc.returncode != 0 or not target.is_file():
                failures.append({
                    "source": str(source),
                    "error": proc.stderr.strip() or proc.stdout.strip() or "Quick Look failed",
                })
        c.log(f"Prepared {min(start + len(chunk), len(sources))}/{len(sources)} Quick Look thumbnails")
    return targets, failures


def capture_at(image: Image.Image, source: Path) -> str:
    exif = image.getexif()
    for tag in (36867, 36868, 306):
        value = exif.get(tag)
        if value:
            try:
                return datetime.strptime(str(value), "%Y:%m:%d %H:%M:%S").isoformat()
            except ValueError:
                pass
    return datetime.fromtimestamp(source.stat().st_mtime, tz=timezone.utc).isoformat()


def gps_decimal(image: Image.Image) -> tuple[float, float] | None:
    try:
        gps = image.getexif().get_ifd(34853)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if not gps or 2 not in gps or 4 not in gps:
        return None

    def convert(parts) -> float:
        degrees, minutes, seconds = (float(value) for value in parts)
        return degrees + minutes / 60 + seconds / 3600

    latitude = convert(gps[2])
    longitude = convert(gps[4])
    if gps.get(1) == "S":
        latitude *= -1
    if gps.get(3) == "W":
        longitude *= -1
    return round(latitude, 4), round(longitude, 4)


def load_record(source: Path, thumb: Path) -> dict:
    with Image.open(thumb) as raw:
        image = ImageOps.exif_transpose(raw)
        captured = capture_at(raw, source)
        gps = gps_decimal(raw)
        width, height = image.size
    return {
        "source": str(source.resolve()),
        "thumbnail": str(thumb.resolve()),
        "filename": source.name,
        "bytes": source.stat().st_size,
        "capture_at": captured,
        "gps": list(gps) if gps else None,
        "thumbnail_width": width,
        "thumbnail_height": height,
    }


def draw_sheet(records: list[dict], out_path: Path, columns: int, rows: int, cell_width: int) -> None:
    image_height = round(cell_width * 0.82)
    label_height = 42
    cell_height = image_height + label_height
    sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "#16181b")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=max(12, cell_width // 14))
    small = ImageFont.load_default(size=max(10, cell_width // 17))
    for index, record in enumerate(records):
        x = (index % columns) * cell_width
        y = (index // columns) * cell_height
        with Image.open(record["thumbnail"]) as raw:
            thumb = ImageOps.exif_transpose(raw).convert("RGB")
            thumb.thumbnail((cell_width - 8, image_height - 8), Image.Resampling.LANCZOS)
            paste_x = x + (cell_width - thumb.width) // 2
            paste_y = y + (image_height - thumb.height) // 2
            sheet.paste(thumb, (paste_x, paste_y))
        draw.text((x + 5, y + image_height + 2), record["filename"][:28], font=font, fill="white")
        draw.text((x + 5, y + image_height + 21), record["capture_at"][:16], font=small, fill="#bbc1c9")
    sheet.save(out_path, "JPEG", quality=88, optimize=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--in-dir", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--columns", type=int, default=8)
    parser.add_argument("--rows", type=int, default=6)
    parser.add_argument("--cell-width", type=int, default=220)
    parser.add_argument("--thumb-size", type=int, default=480)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--thumbnail-engine", choices=["quicklook", "sips"], default="quicklook")
    args = parser.parse_args()
    c.set_tool("photo_review_contact_sheets")

    source_root = Path(args.in_dir).resolve()
    out_root = Path(args.out_dir).resolve()
    if not source_root.is_dir():
        c.fail(f"Input directory not found: {source_root}", code="not_found")
    if args.columns < 1 or args.rows < 1 or args.cell_width < 100 or args.thumb_size < 100:
        c.fail("Invalid contact-sheet dimensions.", code="bad_input", exit_code=2)

    sources = image_files(source_root)
    if not sources:
        c.fail("No supported static images found.", code="not_found")
    thumbs_dir = out_root / "thumbnails"
    sheets_dir = out_root / "contact-sheets"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    sheets_dir.mkdir(parents=True, exist_ok=True)

    if args.thumbnail_engine == "quicklook":
        targets, failures = make_quicklook_thumbs(sources, thumbs_dir, args.thumb_size)
    else:
        targets = [thumbs_dir / thumb_name(index, source) for index, source in enumerate(sources, start=1)]
        failures = []
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as executor:
            pending = {
                executor.submit(make_sips_thumb, source, target, args.thumb_size): (source, target)
                for source, target in zip(sources, targets)
            }
            completed = 0
            for future in as_completed(pending):
                source, _ = pending[future]
                completed += 1
                try:
                    future.result()
                except Exception as exc:  # noqa: BLE001 - audit records every decoder failure
                    failures.append({"source": str(source), "error": str(exc)})
                if completed % 100 == 0 or completed == len(pending):
                    c.log(f"Prepared {completed}/{len(pending)} thumbnails")

    failed_sources = {item["source"] for item in failures}
    records = [
        load_record(source, target)
        for source, target in zip(sources, targets)
        if str(source) not in failed_sources and target.is_file()
    ]
    records.sort(key=lambda item: (item["capture_at"], item["filename"]))
    per_sheet = args.columns * args.rows
    sheets = []
    for sheet_index, start in enumerate(range(0, len(records), per_sheet), start=1):
        out_path = sheets_dir / f"sheet-{sheet_index:03d}.jpg"
        draw_sheet(records[start:start + per_sheet], out_path, args.columns, args.rows, args.cell_width)
        sheets.append(str(out_path))

    inventory_path = out_root / "review-inventory.json"
    inventory = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(source_root),
        "count": len(records),
        "failures": failures,
        "contact_sheets": sheets,
        "images": records,
    }
    inventory_path.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    c.emit({
        "input_dir": str(source_root),
        "output_dir": str(out_root),
        "inventory": str(inventory_path),
        "count": len(records),
        "failed": len(failures),
        "contact_sheets": sheets,
    })


if __name__ == "__main__":
    main()
