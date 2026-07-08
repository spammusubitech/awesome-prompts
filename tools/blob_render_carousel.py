#!/usr/bin/env python3
"""blob_render_carousel - render Blob carousel JSON specs to TikTok-ready PNGs.

The transcript-inspired workflow is:
  strategy/idea file -> JSON carousel spec -> local photo bank or generated
  editorial background -> 1080x1920 slide PNGs -> review -> optional Postiz
  draft scheduling.

Usage:
  python3 tools/blob_render_carousel.py --spec workspace/blob-production/carousels/2026-07-05/example.json
  python3 tools/blob_render_carousel.py --in-dir workspace/blob-production/carousels/2026-07-05
  python3 tools/blob_render_carousel.py --in-dir ... --hook-bank workspace/blob-production/photo-banks/hooks --image-bank workspace/blob-production/photo-banks/lifestyle
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import textwrap
from datetime import date, datetime, timezone
from pathlib import Path

import _common as c

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
except ImportError:  # pragma: no cover - exercised by tool runtime
    c.set_tool("blob_render_carousel")
    c.fail(
        "Pillow is required. Install `Pillow` or run with the bundled Codex Python runtime.",
        code="missing_dependency",
        dependency="Pillow",
    )


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_IN_DIR = REPO_ROOT / "workspace" / "blob-production" / "carousels"
DEFAULT_OUT_ROOT = REPO_ROOT / "workspace" / "blob-production" / "ready"
W, H = 1080, 1920
SAFE_X = 92
SAFE_TOP = 160
SAFE_BOTTOM = 170

PALETTES = [
    {"bg1": "#f3eee6", "bg2": "#d8d0c5", "ink": "#171717", "muted": "#5b5a55", "accent": "#51665a", "panel": "#fbfaf7"},
    {"bg1": "#eef1ee", "bg2": "#c8d2cb", "ink": "#111313", "muted": "#58605c", "accent": "#2f5b63", "panel": "#f7f9f7"},
    {"bg1": "#eceff3", "bg2": "#c7ced7", "ink": "#101214", "muted": "#555d66", "accent": "#405c7a", "panel": "#f8f9fb"},
    {"bg1": "#f1eee9", "bg2": "#d7d1c8", "ink": "#141210", "muted": "#625d55", "accent": "#6c604f", "panel": "#fbfaf8"},
]

FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Avenir Next.ttc",
    "/System/Library/Fonts/Supplemental/Avenir.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]

NATIVE_FONT_CANDIDATES = {
    "bold": [
        "/System/Library/Fonts/HelveticaNeue.ttc",
        "/Library/Fonts/SF-Pro-Text-Heavy.otf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ],
    "regular": [
        "/System/Library/Fonts/HelveticaNeue.ttc",
        "/Library/Fonts/SF-Pro-Text-Regular.otf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ],
}


def load_font(paths: list[str], size: int, bold: bool = False):
    for path in paths:
        if Path(path).exists():
            try:
                index = 1 if bold and path.endswith(".ttc") else 0
                return ImageFont.truetype(path, size=size, index=index)
            except Exception:
                continue
    return ImageFont.load_default(size=size)


def font(size: int, bold: bool = False):
    return load_font(FONT_CANDIDATES, size, bold=bold)


def native_font(size: int, bold: bool = True):
    key = "bold" if bold else "regular"
    return load_font(NATIVE_FONT_CANDIDATES[key], size, bold=bold)


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def blend(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(a[i] * (1 - t) + b[i] * t) for i in range(3))


def gradient_bg(palette: dict, seed: int) -> Image.Image:
    top = hex_to_rgb(palette["bg1"])
    bottom = hex_to_rgb(palette["bg2"])
    img = Image.new("RGB", (W, H), top)
    px = img.load()
    for y in range(H):
        t = y / (H - 1)
        color = blend(top, bottom, t)
        for x in range(W):
            px[x, y] = color

    random.seed(seed)
    noise = Image.effect_noise((W, H), 8).convert("L")
    noise = ImageOps.colorize(noise, black="#000000", white="#ffffff").convert("RGB")
    img = Image.blend(img, noise, 0.018)
    return img


def crop_cover(path: Path) -> Image.Image:
    img = Image.open(path).convert("RGB")
    img = ImageOps.exif_transpose(img)
    return ImageOps.fit(img, (W, H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))


def soften_photo(img: Image.Image, palette: dict) -> Image.Image:
    img = ImageEnhance.Color(img).enhance(0.75)
    img = ImageEnhance.Contrast(img).enhance(0.9)
    overlay = gradient_bg(palette, 7).convert("RGBA")
    overlay.putalpha(72)
    img = img.convert("RGBA")
    img.alpha_composite(overlay)
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    sd.rectangle([0, 0, W, H], fill=(255, 255, 255, 42))
    sd.rectangle([0, int(H * 0.62), W, H], fill=(0, 0, 0, 34))
    img.alpha_composite(shade)
    return img.convert("RGB")


def draw_faux_lifestyle(draw: ImageDraw.ImageDraw, palette: dict, slide_num: int) -> None:
    ink = hex_to_rgb(palette["ink"])
    muted = hex_to_rgb(palette["muted"])
    accent = hex_to_rgb(palette["accent"])
    panel = hex_to_rgb(palette["panel"])

    # Desk plane
    draw.polygon([(0, 1280), (W, 1110), (W, H), (0, H)], fill=blend(panel, muted, 0.06))

    # Notebook
    nb = [650, 1180, 990, 1600]
    draw.rounded_rectangle(nb, radius=26, fill=blend(panel, accent, 0.04), outline=blend(muted, panel, 0.35), width=3)
    for y in range(1258, 1530, 52):
        draw.line([700, y, 940, y - 16], fill=blend(muted, panel, 0.45), width=2)

    # Phone
    phone_x = 110 + (slide_num % 3) * 34
    phone = [phone_x, 1235, phone_x + 220, 1680]
    draw.rounded_rectangle(phone, radius=38, fill=blend(ink, accent, 0.12))
    draw.rounded_rectangle([phone[0] + 14, phone[1] + 18, phone[2] - 14, phone[3] - 18], radius=27, fill=blend(ink, panel, 0.07))
    draw.rounded_rectangle([phone[0] + 68, phone[1] + 36, phone[2] - 68, phone[1] + 46], radius=5, fill=blend(muted, ink, 0.35))

    # Coffee / lamp circle
    cx, cy = 450, 1450
    draw.ellipse([cx - 90, cy - 90, cx + 90, cy + 90], fill=blend(panel, accent, 0.12), outline=blend(muted, panel, 0.25), width=5)
    draw.ellipse([cx - 55, cy - 55, cx + 55, cy + 55], fill=blend(accent, ink, 0.25))

    # Small accent tabs
    for i in range(3):
        x = 765 + i * 50
        draw.rounded_rectangle([x, 1140 - i * 20, x + 92, 1164 - i * 20], radius=12, fill=blend(accent, panel, 0.3))


def text_size(draw: ImageDraw.ImageDraw, text: str, fnt) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=fnt)
    return box[2] - box[0], box[3] - box[1]


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> list[str]:
    lines: list[str] = []
    for para in str(text).splitlines() or [""]:
        words = para.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            test = f"{current} {word}"
            if text_size(draw, test, fnt)[0] <= max_width:
                current = test
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    bold: bool,
    loader=font,
    line_height: float = 1.12,
) -> tuple[object, list[str], int]:
    for size in range(start, minimum - 1, -2):
        fnt = loader(size, bold=bold)
        lines = wrap_lines(draw, text, fnt, max_width)
        line_h = math.ceil(size * line_height)
        total_h = len(lines) * line_h
        if total_h <= max_height and all(text_size(draw, line, fnt)[0] <= max_width for line in lines):
            return fnt, lines, line_h
    fnt = loader(minimum, bold=bold)
    return fnt, wrap_lines(draw, text, fnt, max_width), math.ceil(minimum * line_height)


def draw_multiline(draw: ImageDraw.ImageDraw, xy: tuple[int, int], lines: list[str], fnt, fill, line_h: int, anchor_center: bool = False) -> int:
    x, y = xy
    for line in lines:
        draw_x = x
        if anchor_center:
            draw_x = x - text_size(draw, line, fnt)[0] // 2
        draw.text((draw_x, y), line, font=fnt, fill=fill)
        y += line_h
    return y


def draw_top_chrome(draw: ImageDraw.ImageDraw, palette: dict, slide_num: int, total: int) -> None:
    muted = hex_to_rgb(palette["muted"])
    accent = hex_to_rgb(palette["accent"])
    small = font(28, bold=True)
    draw.text((SAFE_X, 78), "BLOB / ATTENTION RESET", font=small, fill=muted)
    draw.text((W - SAFE_X - 72, 78), f"{slide_num}/{total}", font=small, fill=muted)
    progress_w = W - 2 * SAFE_X
    draw.rounded_rectangle([SAFE_X, 132, SAFE_X + progress_w, 141], radius=5, fill=(*muted, 80))
    draw.rounded_rectangle([SAFE_X, 132, SAFE_X + int(progress_w * slide_num / total), 141], radius=5, fill=accent)


def draw_centered_stroked(draw: ImageDraw.ImageDraw, center_x: int, y: int, lines: list[str], fnt, fill, stroke_fill, line_h: int, stroke_width: int = 5) -> int:
    for line in lines:
        tw = text_size(draw, line, fnt)[0]
        draw.text(
            (center_x - tw // 2, y),
            line,
            font=fnt,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
        )
        y += line_h
    return y


def text_block_height(lines: list[str], line_h: int, padding_y: int) -> int:
    return len(lines) * line_h + 2 * padding_y


def draw_native_sticker_text(
    draw: ImageDraw.ImageDraw,
    y: int,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    *,
    center_x: int = W // 2,
) -> int:
    fnt, lines, line_h = fit_font(
        draw,
        text,
        max_width=max_width,
        max_height=max_height,
        start=start,
        minimum=minimum,
        bold=True,
        loader=native_font,
        line_height=1.04,
    )
    pad_x = 20
    pad_y = 5
    gap = -4
    radius = 9
    cursor = y
    for line in lines:
        tw, th = text_size(draw, line, fnt)
        box_w = tw + pad_x * 2
        box_h = line_h + pad_y * 2
        x = center_x - box_w // 2
        draw.rounded_rectangle(
            [x, cursor, x + box_w, cursor + box_h],
            radius=radius,
            fill=(255, 255, 255, 246),
        )
        draw.text(
            (center_x - tw // 2, cursor + pad_y + max(0, (line_h - th) // 2) - 2),
            line,
            font=fnt,
            fill=(0, 0, 0),
        )
        cursor += box_h + gap
    return cursor


def draw_native_stroked_text(
    draw: ImageDraw.ImageDraw,
    y: int,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    *,
    stroke_width: int,
    center_x: int = W // 2,
) -> int:
    fnt, lines, line_h = fit_font(
        draw,
        text,
        max_width=max_width,
        max_height=max_height,
        start=start,
        minimum=minimum,
        bold=True,
        loader=native_font,
        line_height=1.02,
    )
    return draw_centered_stroked(
        draw,
        center_x,
        y,
        lines,
        fnt,
        fill=(255, 255, 255),
        stroke_fill=(0, 0, 0),
        line_h=line_h,
        stroke_width=stroke_width,
    )


def draw_native_box(draw: ImageDraw.ImageDraw, y: int, headline: str, body: str | None, palette: dict, center: bool = True) -> int:
    ink = hex_to_rgb(palette["ink"])
    muted = hex_to_rgb(palette["muted"])
    panel = (255, 255, 255)
    max_w = W - 150
    pad_x = 34
    pad_y = 28

    hf, hlines, hh = fit_font(draw, headline, max_w - 2 * pad_x, 250, 58, 34, bold=True)
    body_lines: list[str] = []
    bf = None
    bh = 0
    if body:
        bf, body_lines, bh = fit_font(draw, body, max_w - 2 * pad_x, 260, 38, 27, bold=False)

    content_h = len(hlines) * hh + (18 if body_lines else 0) + len(body_lines) * bh
    box_h = content_h + 2 * pad_y
    box_w = max(
        max((text_size(draw, line, hf)[0] for line in hlines), default=0),
        max((text_size(draw, line, bf)[0] for line in body_lines), default=0) if bf else 0,
    ) + 2 * pad_x
    box_w = min(max_w, max(360, box_w))
    x = (W - box_w) // 2 if center else SAFE_X
    draw.rounded_rectangle([x, y, x + box_w, y + box_h], radius=18, fill=(*panel, 232))

    cursor = y + pad_y
    for line in hlines:
        tx = x + (box_w - text_size(draw, line, hf)[0]) // 2
        draw.text((tx, cursor), line, font=hf, fill=ink)
        cursor += hh
    if body_lines and bf:
        cursor += 18
        for line in body_lines:
            tx = x + (box_w - text_size(draw, line, bf)[0]) // 2
            draw.text((tx, cursor), line, font=bf, fill=muted)
            cursor += bh
    return y + box_h


def native_photo_bg(image_path: Path | None, palette: dict, seed: int) -> Image.Image:
    if image_path:
        img = crop_cover(image_path)
        img = ImageEnhance.Color(img).enhance(0.9)
        img = ImageEnhance.Contrast(img).enhance(0.99)
        img = ImageEnhance.Brightness(img).enhance(0.98)
        # Native TikTok text needs contrast, but the image should still read as a photo.
        veil = Image.new("RGBA", (W, H), (0, 0, 0, 12))
        out = img.convert("RGBA")
        out.alpha_composite(veil)
        return out.convert("RGB")

    # Testing fallback only. Post-ready runs should pass a real photo bank.
    img = gradient_bg(palette, seed)
    draw_faux_lifestyle(ImageDraw.Draw(img), palette, seed)
    return img


def render_native_slide(spec: dict, slide: dict, out_path: Path, image_path: Path | None, seed: int, text_mode: str = "stroked") -> None:
    palette = PALETTES[seed % len(PALETTES)]
    img = native_photo_bg(image_path, palette, seed)
    canvas = img.convert("RGBA")
    draw = ImageDraw.Draw(canvas, "RGBA")

    if slide["role"] == "cover":
        text = slide.get("text", spec["cover_text"])
        draw_native_stroked_text(draw, 230, text, W - 160, 500, 62, 38, stroke_width=5)
    elif slide["role"] == "cta":
        text = f"{slide.get('headline', 'Make scrolling harder')}\n{slide.get('text', spec.get('final_cta', ''))}"
        y = 260 if not image_path else 1040
        if text_mode == "stickers":
            draw_native_sticker_text(draw, y, text, W - 360, 560, 40, 26)
        else:
            draw_native_stroked_text(draw, y, text, W - 170, 560, 42, 28, stroke_width=4)
    else:
        text = f"{slide.get('headline') or slide.get('text', '')}\n{slide.get('text', '')}".strip()
        y = 230 if slide["slide"] % 2 else 300
        if text_mode == "stickers":
            draw_native_sticker_text(draw, y, text, W - 360, 620, 40, 26)
        else:
            draw_native_stroked_text(draw, y, text, W - 170, 620, 42, 28, stroke_width=4)

    # No baked-in counter: TikTok adds carousel UI natively.
    canvas.convert("RGB").save(out_path, "PNG", optimize=True)


def render_editorial_slide(spec: dict, slide: dict, out_path: Path, image_path: Path | None, seed: int) -> None:
    palette = PALETTES[seed % len(PALETTES)]
    if image_path:
        img = soften_photo(crop_cover(image_path), palette)
    else:
        img = gradient_bg(palette, seed)
        draw_faux_lifestyle(ImageDraw.Draw(img), palette, slide["slide"])
    canvas = img.convert("RGBA")
    draw = ImageDraw.Draw(canvas, "RGBA")

    ink = hex_to_rgb(palette["ink"])
    muted = hex_to_rgb(palette["muted"])
    panel = hex_to_rgb(palette["panel"])
    accent = hex_to_rgb(palette["accent"])

    draw_top_chrome(draw, palette, slide["slide"], len(spec["slides"]))

    if slide["role"] == "cover":
        text = slide.get("text", spec["cover_text"])
        fnt, lines, line_h = fit_font(draw, text, W - 2 * SAFE_X, 620, 112, 58, bold=True)
        y = 280
        draw_multiline(draw, (SAFE_X, y), lines, fnt, ink, line_h)
        sub = "A practical reset for people who keep disappearing into their phone."
        sf = font(38)
        sub_lines = wrap_lines(draw, sub, sf, W - 2 * SAFE_X)
        draw_multiline(draw, (SAFE_X, y + len(lines) * line_h + 42), sub_lines, sf, muted, 50)
    elif slide["role"] == "cta":
        draw.rounded_rectangle([SAFE_X, 360, W - SAFE_X, 1080], radius=34, fill=(*panel, 212))
        hf, hlines, hh = fit_font(draw, slide.get("headline", "Make scrolling harder"), W - 2 * SAFE_X - 92, 210, 82, 44, bold=True)
        y = 430
        y = draw_multiline(draw, (SAFE_X + 46, y), hlines, hf, ink, hh)
        bf, blines, bh = fit_font(draw, slide.get("text", spec.get("final_cta", "")), W - 2 * SAFE_X - 92, 310, 52, 34, bold=False)
        draw_multiline(draw, (SAFE_X + 46, y + 34), blines, bf, muted, bh)
        pill = "BLOB" if spec.get("notes", {}).get("cta_enabled", True) else "SAVE THIS"
        pf = font(28, bold=True)
        pill_x = SAFE_X + 46
        pill_w = text_size(draw, pill, pf)[0] + 58
        draw.rounded_rectangle([pill_x, 970, pill_x + pill_w, 1022], radius=26, fill=accent)
        draw.text((pill_x + 29, 983), pill, font=pf, fill=panel)
    else:
        headline = slide.get("headline") or slide.get("text", "")
        body = slide.get("text", "")
        hf, hlines, hh = fit_font(draw, headline, W - 2 * SAFE_X, 275, 78, 42, bold=True)
        y = 300
        y = draw_multiline(draw, (SAFE_X, y), hlines, hf, ink, hh)
        bf, blines, bh = fit_font(draw, body, W - 2 * SAFE_X, 450, 54, 34, bold=False)
        draw_multiline(draw, (SAFE_X, y + 40), blines, bf, muted, bh)

    # Footer title, kept tiny so it doesn't read as an ad.
    footer = font(26)
    draw.text((SAFE_X, H - SAFE_BOTTOM + 50), "reduce automatic scrolling", font=footer, fill=(*muted, 210))
    canvas.convert("RGB").save(out_path, "PNG", optimize=True)


def render_slide(spec: dict, slide: dict, out_path: Path, image_path: Path | None, seed: int, style: str, native_text_mode: str) -> None:
    if style == "native":
        render_native_slide(spec, slide, out_path, image_path, seed, native_text_mode)
    else:
        render_editorial_slide(spec, slide, out_path, image_path, seed)


def image_files(path: Path | None) -> list[Path]:
    if not path or not path.exists():
        return []
    exts = {".jpg", ".jpeg", ".png", ".webp"}
    return sorted(p for p in path.rglob("*") if p.suffix.lower() in exts)


def stable_seed(value: str) -> int:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def choose_image(slide: dict, hook_bank: list[Path], body_bank: list[Path], offset: int) -> Path | None:
    if slide["role"] == "cover" and hook_bank:
        return hook_bank[(offset + slide["slide"] - 1) % len(hook_bank)]
    if body_bank:
        return body_bank[(offset + slide["slide"] - 1) % len(body_bank)]
    if hook_bank:
        return hook_bank[(offset + slide["slide"] - 1) % len(hook_bank)]
    return None


def contact_sheet(slide_paths: list[Path], out_path: Path) -> None:
    thumb_w, thumb_h = 216, 384
    sheet = Image.new("RGB", (thumb_w * len(slide_paths), thumb_h), "#f5f3ef")
    for idx, path in enumerate(slide_paths):
        img = Image.open(path).convert("RGB")
        img.thumbnail((thumb_w, thumb_h), Image.Resampling.LANCZOS)
        sheet.paste(img, (idx * thumb_w, 0))
    sheet.save(out_path, "PNG", optimize=True)


def write_image_prompt_sheet(spec: dict, deck_dir: Path) -> Path:
    path = deck_dir / "pinterest-inspired-image-prompts.md"
    lines = [
        f"# Image Prompts / Pinterest Search Brief — {spec.get('title', '')}",
        "",
        "Use these to source licensed/owned photos or generate Pinterest-inspired visuals. Do not assume random Pinterest images are cleared for reposting.",
        "",
    ]
    for slide in spec["slides"]:
        base = slide.get("visual_direction", "faceless aesthetic lifestyle image")
        lines.extend([
            f"## Slide {slide['slide']}",
            f"- **Search phrase**: {base}",
            f"- **Generation prompt**: vertical 9:16 faceless motivational lifestyle photo, {base}, no visible face as the subject, no text in the image, no logo, clean Pinterest aesthetic, muted neutral palette, realistic iPhone/photo look, not glossy stock photography.",
            "",
        ])
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def render_spec(spec_path: Path, out_root: Path, hook_bank: list[Path], body_bank: list[Path], style: str, native_text_mode: str) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    deck_dir = out_root / spec_path.stem
    deck_dir.mkdir(parents=True, exist_ok=True)
    slide_paths = []
    seed = stable_seed(spec.get("title", spec_path.stem))
    bank_size = max(len(hook_bank), len(body_bank), 1)
    offset = seed % bank_size
    for slide in spec["slides"]:
        out_path = deck_dir / f"slide_{slide['slide']:02d}.png"
        image_path = choose_image(slide, hook_bank, body_bank, offset)
        render_slide(spec, slide, out_path, image_path, seed + slide["slide"], style, native_text_mode)
        slide_paths.append(out_path)

    caption_path = deck_dir / "caption.txt"
    caption_path.write_text(spec.get("caption", ""), encoding="utf-8")
    prompt_path = write_image_prompt_sheet(spec, deck_dir)
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_spec": rel(spec_path),
        "title": spec.get("title"),
        "style": style,
        "native_text_mode": native_text_mode if style == "native" else None,
        "caption": rel(caption_path),
        "image_prompts": rel(prompt_path),
        "slides": [rel(path) for path in slide_paths],
        "postiz_note": "Review these files, then schedule as a Postiz draft only. Do not pass --live unless explicitly approved.",
    }
    manifest_path = deck_dir / "render-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    contact_sheet(slide_paths, deck_dir / "preview-contact-sheet.png")
    return {
        "title": spec.get("title"),
        "output_dir": rel(deck_dir),
        "slides": [rel(path) for path in slide_paths],
        "caption": rel(caption_path),
        "image_prompts": rel(prompt_path),
        "preview": rel(deck_dir / "preview-contact-sheet.png"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Render Blob carousel specs to 1080x1920 PNGs.")
    parser.add_argument("--spec", help="Single carousel JSON spec.")
    parser.add_argument("--in-dir", help="Directory of carousel JSON specs.")
    parser.add_argument("--out-root", help="Output root. Defaults to workspace/blob-production/ready/YYYY-MM-DD.")
    parser.add_argument("--hook-bank", help="Optional local image bank for cover/hook slides.")
    parser.add_argument("--image-bank", help="Optional local image bank for body/CTA slides.")
    parser.add_argument("--style", choices=["native", "editorial"], default="native", help="native = basic TikTok text overlays on photos; editorial = branded template.")
    parser.add_argument("--native-text-mode", choices=["stroked", "stickers"], default="stroked", help="Native overlay treatment. `stroked` is the premium TikTok-like default; `stickers` uses white background strips.")
    parser.add_argument("--require-images", action="store_true", help="Fail if no photo-bank images are found.")
    parser.add_argument("--limit", type=int, help="Limit number of decks rendered from --in-dir.")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args()
    c.set_tool("blob_render_carousel")

    if not args.spec and not args.in_dir:
        c.fail("Pass --spec or --in-dir.", code="bad_input", exit_code=2)

    out_root = Path(args.out_root) if args.out_root else DEFAULT_OUT_ROOT / args.date
    if not out_root.is_absolute():
        out_root = REPO_ROOT / out_root
    out_root.mkdir(parents=True, exist_ok=True)

    hook_bank = image_files((REPO_ROOT / args.hook_bank) if args.hook_bank and not Path(args.hook_bank).is_absolute() else Path(args.hook_bank) if args.hook_bank else None)
    body_bank = image_files((REPO_ROOT / args.image_bank) if args.image_bank and not Path(args.image_bank).is_absolute() else Path(args.image_bank) if args.image_bank else None)
    if args.require_images and not (hook_bank or body_bank):
        c.fail(
            "No image-bank photos found. Add images to workspace/blob-production/photo-banks/hooks or lifestyle, or omit --require-images for a layout-only test render.",
            code="missing_photo_bank",
        )

    if args.spec:
        spec_paths = [Path(args.spec)]
    else:
        in_dir = Path(args.in_dir)
        if not in_dir.is_absolute():
            in_dir = REPO_ROOT / in_dir
        spec_paths = sorted(p for p in in_dir.glob("*.json") if p.name != "batch-manifest.json")
    spec_paths = [p if p.is_absolute() else REPO_ROOT / p for p in spec_paths]
    if args.limit:
        spec_paths = spec_paths[: args.limit]
    if not spec_paths:
        c.fail("No carousel JSON specs found.", code="not_found")

    rendered = [render_spec(path, out_root, hook_bank, body_bank, args.style, args.native_text_mode) for path in spec_paths]
    batch_manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "output_root": rel(out_root),
        "count": len(rendered),
        "style": args.style,
        "native_text_mode": args.native_text_mode if args.style == "native" else None,
        "hook_bank_count": len(hook_bank),
        "image_bank_count": len(body_bank),
        "rendered": rendered,
    }
    (out_root / "render-batch-manifest.json").write_text(
        json.dumps(batch_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    c.emit(batch_manifest)


if __name__ == "__main__":
    main()
