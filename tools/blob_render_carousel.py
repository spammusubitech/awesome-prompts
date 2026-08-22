#!/usr/bin/env python3
"""blob_render_carousel - render Blob carousel JSON specs to TikTok-ready PNGs.

The transcript-inspired workflow is:
  strategy/idea file -> JSON carousel spec -> local photo bank or generated
  editorial background -> account-sized slide PNGs -> review -> optional Postiz
  draft scheduling.

Usage:
  python3 tools/blob_render_carousel.py --spec workspace/accounts/blob/production/carousels/2026-07-05/example.json
  python3 tools/blob_render_carousel.py --in-dir workspace/accounts/blob/production/carousels/2026-07-05
  python3 tools/blob_render_carousel.py --in-dir ... --hook-bank workspace/accounts/blob/production/photo-banks/hooks --image-bank workspace/accounts/blob/production/photo-banks/lifestyle
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import textwrap
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import _common as c
import caption_policy
import content_manifest as cm
from carousel_fonts import TIKTOK_SANS_FAMILY, tiktok_sans_font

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
DEFAULT_ACCOUNT_ROOT = REPO_ROOT / "workspace" / "accounts" / "blob"
DEFAULT_IN_DIR = DEFAULT_ACCOUNT_ROOT / "production" / "carousels"
DEFAULT_OUT_ROOT = DEFAULT_ACCOUNT_ROOT / "production" / "ready"
W, H = 1080, 1920
CANVAS_ASPECT_RATIO = "9:16"
SAFE_X = 92
SAFE_TOP = 210
SAFE_BOTTOM = 170
TEXT_EDGE_BAND = 0.18
TEXT_SAFE_TOP = int(H * TEXT_EDGE_BAND)
TEXT_SAFE_BOTTOM = int(H * (1 - TEXT_EDGE_BAND))
TEXT_AVOID_GAP = 44
LINE_METRIC_SAMPLE = "AgypQj"
TIKTOK_BOX_PRESET = "tiktok-native-white-box-v3"
TIKTOK_BOX_SAFE_TOP_RATIO = 0.095
TIKTOK_BOX_FONT_WEIGHT = 600
TIKTOK_BOX_PAD_X_RATIO = 0.029
TIKTOK_BOX_PAD_Y_RATIO = 0.016
TIKTOK_BOX_RADIUS_RATIO = 0.0115
TIKTOK_BOX_OVERLAP_RATIO = 0.016
TIKTOK_BOX_EDGE_SNAP_RATIO = 0.025
TIKTOK_BOX_BLOCK_GAP_RATIO = 0.029
TIKTOK_BOX_MASK_SCALE = 4
CINEFILM_50_PRESET = "tiktok-cinefilm-50-v2"
CINEFILM_50_LEGACY_PRESET = "tiktok-cinefilm-50-v1"
# Cubic RGB curves calibrated from six exact before/after Busy Dad Finance
# photo pairs: original iPhone files -> TikTok Cinefilm at 50%.
CINEFILM_50_CURVES = {
    "R": (-0.695129832, 1.286296751, 0.393461110, 0.009615410),
    "G": (0.121799725, 0.213439305, 0.637209616, 0.025361350),
    "B": (0.056726316, 0.293414908, 0.563470907, 0.011852606),
}
# V2 retains the matched V1 tone curves, then applies a regularized quadratic
# 3D color correction learned from the same aligned pairs. Unlike independent
# channel curves, this can deepen amber/orange subjects while pulling excess
# warmth out of neutral whites and grays. Rows correspond to the features
# 1, R, G, B, R², G², B², RG, RB, GB; columns are RGB corrections.
CINEFILM_50_V2_COLOR_CORRECTION = (
    (0.0060869332, -0.0065978409, 0.0066904082),
    (0.0478809645, 0.0326488855, -0.0284441565),
    (-0.0226433078, -0.0596234258, 0.0166502357),
    (-0.0975767186, 0.0504689178, 0.0011571408),
    (0.0184417033, 0.0114184737, -0.0365626745),
    (0.0060905292, -0.0307294194, 0.0298811904),
    (0.0012394989, 0.0302491621, -0.0089349922),
    (0.0127776793, -0.0288470090, 0.0015464392),
    (-0.0074738979, 0.0293720786, 0.0161338329),
    (-0.0023883709, 0.0101866369, 0.0260922655),
)


def normalize_photo_filter_policy(value: object) -> dict[str, object]:
    """Validate one account's deterministic pre-overlay photo treatment."""
    if value is None:
        return {"name": None, "strength": 0.0, "preset": "none"}
    if not isinstance(value, dict):
        raise ValueError("carousel_photo_filter must be a JSON object")
    preset = str(value.get("preset") or "none").strip()
    if preset == "none":
        return {"name": None, "strength": 0.0, "preset": "none"}
    if preset not in {CINEFILM_50_PRESET, CINEFILM_50_LEGACY_PRESET}:
        raise ValueError(f"Unsupported carousel photo-filter preset: {preset}")
    try:
        strength = float(value.get("strength", 0.5))
    except (TypeError, ValueError) as exc:
        raise ValueError("carousel_photo_filter.strength must be numeric") from exc
    if not math.isclose(strength, 0.5, abs_tol=1e-9):
        raise ValueError(f"{CINEFILM_50_PRESET} is calibrated only for strength 0.5")
    return {"name": "Cinefilm", "strength": 0.5, "preset": preset}


def cubic_curve_lut(coefficients: tuple[float, float, float, float]) -> list[int]:
    """Build one monotonic 8-bit channel curve from normalized cubic terms."""
    a, b, c_value, d = coefficients
    values: list[int] = []
    for source in range(256):
        x = source / 255
        target = ((a * x + b) * x + c_value) * x + d
        values.append(max(0, min(255, round(target * 255))))
    return values


CINEFILM_50_LUT = tuple(
    value
    for channel in ("R", "G", "B")
    for value in cubic_curve_lut(CINEFILM_50_CURVES[channel])
)


def cinefilm_v2_color_point(red: float, green: float, blue: float) -> tuple[float, float, float]:
    """Apply the cross-channel V2 correction to one normalized V1 color."""
    features = (
        1.0,
        red,
        green,
        blue,
        red * red,
        green * green,
        blue * blue,
        red * green,
        red * blue,
        green * blue,
    )
    corrected = []
    for channel, source in enumerate((red, green, blue)):
        delta = sum(
            feature * CINEFILM_50_V2_COLOR_CORRECTION[index][channel]
            for index, feature in enumerate(features)
        )
        corrected.append(max(0.0, min(1.0, source + delta)))
    return tuple(corrected)


CINEFILM_50_V2_LUT = ImageFilter.Color3DLUT.generate(33, cinefilm_v2_color_point)


def apply_photo_filter(img: Image.Image, policy: dict[str, object] | None) -> Image.Image:
    """Apply the locked filter emulation before any carousel text is drawn."""
    normalized = normalize_photo_filter_policy(policy)
    if normalized["preset"] == "none":
        return img.convert("RGB")
    if normalized["preset"] in {CINEFILM_50_PRESET, CINEFILM_50_LEGACY_PRESET}:
        filtered = img.convert("RGB").point(CINEFILM_50_LUT)
        if normalized["preset"] == CINEFILM_50_PRESET:
            filtered = filtered.filter(CINEFILM_50_V2_LUT)
        return filtered
    raise ValueError(f"Unsupported carousel photo-filter preset: {normalized['preset']}")


def configure_canvas(aspect_ratio: str = "9:16", text_safe_top_ratio: float | None = None) -> None:
    """Configure one process-wide canvas before rendering a single-account batch."""
    global H, CANVAS_ASPECT_RATIO, SAFE_TOP, SAFE_BOTTOM
    global TEXT_SAFE_TOP, TEXT_SAFE_BOTTOM, TIKTOK_BOX_SAFE_TOP_RATIO
    heights = {"9:16": 1920, "3:4": 1440}
    if aspect_ratio not in heights:
        raise ValueError(f"Unsupported carousel aspect ratio: {aspect_ratio}")
    if text_safe_top_ratio is not None and not 0.095 <= text_safe_top_ratio <= 0.30:
        raise ValueError("text safe-top ratio must be between 0.095 and 0.30")
    H = heights[aspect_ratio]
    CANVAS_ASPECT_RATIO = aspect_ratio
    SAFE_TOP = round(H * (210 / 1920))
    SAFE_BOTTOM = round(H * (170 / 1920))
    TEXT_SAFE_TOP = int(H * TEXT_EDGE_BAND)
    TEXT_SAFE_BOTTOM = int(H * (1 - TEXT_EDGE_BAND))
    TIKTOK_BOX_SAFE_TOP_RATIO = text_safe_top_ratio or 0.095


def account_render_policy(spec_paths: list[Path]) -> dict[str, object]:
    """Load shared render dimensions from a single account's local config."""
    policies: list[dict[str, object]] = []
    for spec_path in spec_paths:
        account = caption_policy.infer_account(spec_path)
        if not account:
            continue
        config_path = REPO_ROOT / "workspace" / "accounts" / account / "ops" / "content-loop.json"
        if not config_path.is_file():
            continue
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read render policy from {config_path}: {exc}") from exc
        policy = {
            "account": account,
            "aspect_ratio": config.get("carousel_aspect_ratio", "9:16"),
            "text_safe_top_ratio": config.get("carousel_text_safe_top_ratio"),
            "photo_filter": normalize_photo_filter_policy(config.get("carousel_photo_filter")),
        }
        if policy not in policies:
            policies.append(policy)
    if len(policies) > 1:
        raise ValueError("One render batch cannot mix account canvas policies")
    return policies[0] if policies else {
        "account": None,
        "aspect_ratio": "9:16",
        "text_safe_top_ratio": None,
        "photo_filter": normalize_photo_filter_policy(None),
    }


def validate_account_carousel_copy(spec: dict, spec_path: Path) -> None:
    """Reject account-specific phrases that should never reach a rendered deck."""
    account = caption_policy.infer_account(spec_path)
    if not account:
        return
    config_path = REPO_ROOT / "workspace" / "accounts" / account / "ops" / "content-loop.json"
    if not config_path.is_file():
        return
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read carousel copy policy from {config_path}: {exc}") from exc
    creative_policy = config.get("creative_policy", {})
    if creative_policy is None:
        creative_policy = {}
    if not isinstance(creative_policy, dict):
        raise ValueError("creative_policy must be a JSON object")
    forbidden = creative_policy.get("forbidden_carousel_phrases", [])
    if not isinstance(forbidden, list) or any(
        not isinstance(value, str) or not value.strip() for value in forbidden
    ):
        raise ValueError("creative_policy.forbidden_carousel_phrases must be an array of non-empty strings")

    fields: list[str] = [str(spec.get("cover_text") or ""), str(spec.get("final_cta") or "")]
    for slide in spec.get("slides", []):
        if not isinstance(slide, dict):
            continue
        fields.extend([str(slide.get("headline") or ""), str(slide.get("text") or "")])
        blocks = slide.get("text_blocks", [])
        if isinstance(blocks, list):
            fields.extend(str(block) for block in blocks)
    folded_copy = "\n".join(fields).casefold()
    for phrase in forbidden:
        if phrase.casefold() in folded_copy:
            raise ValueError(f"{account} carousel copy may not contain: {phrase!r}")

PALETTES = [
    {"bg1": "#f3eee6", "bg2": "#d8d0c5", "ink": "#171717", "muted": "#5b5a55", "accent": "#51665a", "panel": "#fbfaf7"},
    {"bg1": "#eef1ee", "bg2": "#c8d2cb", "ink": "#111313", "muted": "#58605c", "accent": "#2f5b63", "panel": "#f7f9f7"},
    {"bg1": "#eceff3", "bg2": "#c7ced7", "ink": "#101214", "muted": "#555d66", "accent": "#405c7a", "panel": "#f8f9fb"},
    {"bg1": "#f1eee9", "bg2": "#d7d1c8", "ink": "#141210", "muted": "#625d55", "accent": "#6c604f", "panel": "#fbfaf8"},
]


def font(size: int, bold: bool = False):
    """Editorial hierarchy, standardized on TikTok Sans."""
    return tiktok_sans_font(size, weight=700 if bold else 400)


def native_font(size: int, bold: bool = True):
    """Heavy native overlay face, standardized on TikTok Sans."""
    return tiktok_sans_font(size, weight=800 if bold else 400)


def tiktok_box_font(size: int):
    """Load the TikTok Sans SemiBold face used by native white-box overlays."""
    return tiktok_sans_font(size, weight=TIKTOK_BOX_FONT_WEIGHT)


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def zip_entries(zip_path: Path, entries: list[tuple[Path, str]]) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, arcname in entries:
            zf.write(path, arcname)
    return zip_path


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


def crop_cover(path: Path, photo_filter: dict[str, object] | None = None) -> Image.Image:
    img = Image.open(path).convert("RGB")
    img = ImageOps.exif_transpose(img)
    img = ImageOps.fit(img, (W, H), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    return apply_photo_filter(img, photo_filter)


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


def fixed_baseline_offset(
    draw: ImageDraw.ImageDraw,
    fnt,
    slot_height: int,
    *,
    stroke_width: int = 0,
) -> int:
    """Center one canonical font box so every line shares the same baseline."""
    bbox = draw.textbbox(
        (0, 0),
        LINE_METRIC_SAMPLE,
        font=fnt,
        stroke_width=stroke_width,
        anchor="ls",
    )
    ink_height = bbox[3] - bbox[1]
    return (slot_height - ink_height) // 2 - bbox[1]


def fixed_stroked_line_advance(
    draw: ImageDraw.ImageDraw,
    fnt,
    *,
    stroke_width: int,
    line_height: float,
) -> int:
    """Return glyph-independent baseline spacing for outlined TikTok text."""
    bbox = draw.textbbox(
        (0, 0),
        LINE_METRIC_SAMPLE,
        font=fnt,
        stroke_width=stroke_width,
        anchor="ls",
    )
    ink_height = bbox[3] - bbox[1]
    leading = max(2, round(fnt.size * 0.06))
    return max(math.ceil(fnt.size * line_height), ink_height + leading)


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


def clamp_text_y(y: int, block_h: int) -> int:
    if block_h >= TEXT_SAFE_BOTTOM - TEXT_SAFE_TOP:
        return TEXT_SAFE_TOP
    return max(TEXT_SAFE_TOP, min(y, TEXT_SAFE_BOTTOM - block_h))


def text_rect(center_x: int, y: int, block_w: int, block_h: int) -> tuple[int, int, int, int]:
    return (center_x - block_w // 2, y, block_w, block_h)


def rects_intersect(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by


def coerce_box(raw) -> tuple[int, int, int, int] | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    if isinstance(raw, dict):
        if {"x", "y", "w", "h"}.issubset(raw):
            raw = [raw["x"], raw["y"], raw["w"], raw["h"]]
        elif {"left", "top", "right", "bottom"}.issubset(raw):
            raw = [raw["left"], raw["top"], raw["right"] - raw["left"], raw["bottom"] - raw["top"]]
        else:
            return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        x, y, w, h = [float(value) for value in raw]
    except (TypeError, ValueError):
        return None
    if all(0 <= value <= 1 for value in (x, y, w, h)):
        x, w = x * W, w * W
        y, h = y * H, h * H
    if w <= 0 or h <= 0:
        return None
    return (round(x), round(y), round(w), round(h))


def collect_boxes(value) -> list[tuple[int, int, int, int]]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    box = coerce_box(value)
    if box:
        return [box]
    if not isinstance(value, list):
        return []
    boxes = []
    for item in value:
        box = coerce_box(item)
        if box:
            boxes.append(box)
    return boxes


def face_visible_hint(slide: dict) -> bool:
    haystack = " ".join(str(slide.get(key, "")) for key in ("visual_direction", "design_notes")).lower()
    if any(term in haystack for term in ("faceless", "no face", "face-hidden", "face hidden")):
        return False
    return any(term in haystack for term in ("face-visible", "face visible", "visible face", "selfie", "portrait"))


def slide_avoid_regions(slide: dict) -> list[tuple[int, int, int, int]]:
    boxes: list[tuple[int, int, int, int]] = []
    for key in ("avoid_regions", "avoid_boxes", "face_boxes", "face_box", "subject_boxes", "subject_box"):
        boxes.extend(collect_boxes(slide.get(key)))

    if not boxes and slide.get("role") == "cover" and face_visible_hint(slide):
        # Face-visible source photos commonly put the face in the upper half.
        # Without explicit face boxes, reserve that zone so cover text tries below it.
        boxes.append((0, 0, W, int(H * 0.52)))
    return boxes


def requested_text_position(slide: dict, default: str = "auto") -> str:
    value = str(slide.get("text_position") or slide.get("text_placement") or default).strip().lower()
    aliases = {"top": "upper", "bottom": "lower", "above_face": "above", "below_face": "below"}
    return aliases.get(value, value)


def choose_text_y(
    preferred_y: int,
    block_w: int,
    block_h: int,
    slide: dict,
    *,
    center_x: int = W // 2,
    default_position: str = "auto",
) -> int:
    position = requested_text_position(slide, default_position)
    regions = slide_avoid_regions(slide)
    candidates: list[int] = []
    clamped_preferred = clamp_text_y(preferred_y, block_h)

    def add(y: int) -> None:
        y = clamp_text_y(y, block_h)
        if y not in candidates:
            candidates.append(y)

    def add_above_below() -> None:
        for region in sorted(regions, key=lambda item: item[1]):
            add(region[1] - TEXT_AVOID_GAP - block_h)
        for region in sorted(regions, key=lambda item: item[1] + item[3]):
            add(region[1] + region[3] + TEXT_AVOID_GAP)

    if position in {"above", "below"} and regions:
        ordered_regions = sorted(regions, key=lambda item: item[1])
        if position == "above":
            for region in ordered_regions:
                add(region[1] - TEXT_AVOID_GAP - block_h)
            for region in ordered_regions:
                add(region[1] + region[3] + TEXT_AVOID_GAP)
        else:
            for region in ordered_regions:
                add(region[1] + region[3] + TEXT_AVOID_GAP)
            for region in ordered_regions:
                add(region[1] - TEXT_AVOID_GAP - block_h)
    elif position == "upper":
        add(TEXT_SAFE_TOP)
        add_above_below()
        add(TEXT_SAFE_BOTTOM - block_h)
    elif position == "lower":
        add(TEXT_SAFE_BOTTOM - block_h)
        add_above_below()
        add(TEXT_SAFE_TOP)
    elif position == "center":
        add(TEXT_SAFE_TOP + (TEXT_SAFE_BOTTOM - TEXT_SAFE_TOP - block_h) // 2)
        add_above_below()
    else:
        if regions:
            add_above_below()
        add(clamped_preferred)
        add(TEXT_SAFE_TOP)
        add(TEXT_SAFE_BOTTOM - block_h)
        add(TEXT_SAFE_TOP + (TEXT_SAFE_BOTTOM - TEXT_SAFE_TOP - block_h) // 2)

    for y in candidates:
        candidate_rect = text_rect(center_x, y, block_w, block_h)
        if not any(rects_intersect(candidate_rect, region) for region in regions):
            return y
    return clamped_preferred


def native_sticker_layout(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
) -> tuple[object, list[str], int, int, int]:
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
    widths = [text_size(draw, line, fnt)[0] + pad_x * 2 for line in lines]
    block_w = max(widths, default=0)
    block_h = sum(line_h + pad_y * 2 for _ in lines) + gap * max(0, len(lines) - 1)
    return fnt, lines, line_h, block_w, block_h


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
    fnt, lines, line_h, _, _ = native_sticker_layout(draw, text, max_width, max_height, start, minimum)
    pad_x = 20
    pad_y = 5
    gap = -4
    radius = 9
    cursor = y
    for line in lines:
        tw = text_size(draw, line, fnt)[0]
        box_w = tw + pad_x * 2
        box_h = line_h + pad_y * 2
        x = center_x - box_w // 2
        draw.rounded_rectangle(
            [x, cursor, x + box_w, cursor + box_h],
            radius=radius,
            fill=(255, 255, 255, 246),
        )
        draw.text(
            (center_x, cursor + fixed_baseline_offset(draw, fnt, box_h)),
            line,
            font=fnt,
            fill=(0, 0, 0),
            anchor="ms",
        )
        cursor += box_h + gap
    return cursor


def tiktok_box_text_blocks(spec: dict, slide: dict) -> list[str]:
    """Return separately spaced TikTok text elements for one slide.

    ``text_blocks`` is an optional escape hatch for references that use three or
    more independently positioned thoughts. Without it, the headline and body
    become two blocks, while blank lines inside either field create additional
    blocks. Single newlines remain joined as one stepped multi-line box.
    """
    explicit = slide.get("text_blocks")
    if isinstance(explicit, list):
        blocks = [str(value).strip() for value in explicit if str(value).strip()]
        if blocks:
            return blocks

    def paragraphs(value: object) -> list[str]:
        return [part.strip() for part in re.split(r"\n\s*\n", str(value or "")) if part.strip()]

    if slide.get("role") == "cover":
        return paragraphs(slide.get("text", spec.get("cover_text", "")))

    headline = str(slide.get("headline") or "").strip()
    body = str(slide.get("text") or "").strip()
    blocks = paragraphs(headline)
    if body and body != headline:
        blocks.extend(paragraphs(body))
    if not blocks:
        blocks = paragraphs(spec.get("final_cta", ""))
    return blocks


def _wrap_tiktok_box_explicit_line(
    draw: ImageDraw.ImageDraw,
    explicit_line: str,
    fnt,
    max_width: int,
) -> list[str]:
    """Wrap one authored line and avoid a lone final word when possible."""
    words = explicit_line.split()
    if not words:
        return []
    wrapped = [words[0]]
    for word in words[1:]:
        candidate = f"{wrapped[-1]} {word}"
        if text_size(draw, candidate, fnt)[0] <= max_width:
            wrapped[-1] = candidate
        else:
            wrapped.append(word)

    # TikTok's native layouts look accidental when auto-wrap strands one word
    # on the final line. Pull one word down from the preceding line whenever
    # the resulting two-word line still fits. Explicit one-word authored lines
    # (for example compact lists) never reach this branch.
    if len(words) >= 3 and len(wrapped) > 1 and len(wrapped[-1].split()) == 1:
        previous_words = wrapped[-2].split()
        if len(previous_words) > 1:
            balanced_last = f"{previous_words[-1]} {wrapped[-1]}"
            if text_size(draw, balanced_last, fnt)[0] <= max_width:
                wrapped[-2] = " ".join(previous_words[:-1])
                wrapped[-1] = balanced_last
    return wrapped


def wrap_tiktok_box_lines(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> list[str]:
    """Wrap a block while preserving intentional single-line breaks."""
    lines: list[str] = []
    for explicit_line in str(text).splitlines() or [""]:
        lines.extend(_wrap_tiktok_box_explicit_line(draw, explicit_line, fnt, max_width))
    return lines


def tiktok_box_has_orphan(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> bool:
    """Return true when best-effort balancing still strands a final word."""
    for explicit_line in str(text).splitlines() or [""]:
        words = explicit_line.split()
        wrapped = _wrap_tiktok_box_explicit_line(draw, explicit_line, fnt, max_width)
        if len(words) >= 3 and len(wrapped) > 1 and len(wrapped[-1].split()) == 1:
            return True
    return False


def snap_close_tiktok_box_widths(widths: list[int], threshold: int) -> list[int]:
    """Give neighboring, near-equal lines one shared silhouette edge."""
    if not widths:
        return []
    snapped = list(widths)
    run_start = 0
    for index in range(1, len(widths) + 1):
        continues = index < len(widths) and abs(widths[index] - widths[index - 1]) <= threshold
        if continues:
            continue
        shared_width = max(widths[run_start:index])
        snapped[run_start:index] = [shared_width] * (index - run_start)
        run_start = index
    return snapped


def tiktok_box_layout(
    draw: ImageDraw.ImageDraw,
    blocks: list[str],
    max_box_width: int,
    max_height: int,
    start: int,
    minimum: int,
) -> dict:
    """Fit native-looking stepped white boxes using reference-derived ratios."""
    pad_x = max(18, round(W * TIKTOK_BOX_PAD_X_RATIO))
    # TikTok leaves a touch more vertical breathing room than horizontal scale
    # alone suggests. The matching overlap below preserves the baseline advance.
    pad_y = max(11, round(W * TIKTOK_BOX_PAD_Y_RATIO))
    radius = max(9, round(W * TIKTOK_BOX_RADIUS_RATIO))
    overlap = max(13, round(W * TIKTOK_BOX_OVERLAP_RATIO))
    edge_snap = max(radius * 2, round(W * TIKTOK_BOX_EDGE_SNAP_RATIO))
    block_gap = max(22, round(W * TIKTOK_BOX_BLOCK_GAP_RATIO))
    max_text_width = max_box_width - pad_x * 2

    fitted = None
    # Permit a modest extra reduction when the nominal minimum would otherwise
    # strand one word. This is preferable to publishing a visibly accidental
    # orphan, while retaining a hard readability floor.
    orphan_floor = max(28, round(minimum * 0.80))
    for size in range(start, orphan_floor - 1, -1):
        fnt = tiktok_box_font(size)
        wrapped = [wrap_tiktok_box_lines(draw, block, fnt, max_text_width) for block in blocks]
        orphaned = any(tiktok_box_has_orphan(draw, block, fnt, max_text_width) for block in blocks)
        wrapped = [lines for lines in wrapped if lines]
        line_box_h = size + pad_y * 2
        block_heights = [
            len(lines) * line_box_h - max(0, len(lines) - 1) * overlap
            for lines in wrapped
        ]
        total_h = sum(block_heights) + max(0, len(wrapped) - 1) * block_gap
        widths = [
            text_size(draw, line, fnt)[0] + pad_x * 2
            for lines in wrapped
            for line in lines
        ]
        fitted = {
            "font": fnt,
            "font_size": size,
            "blocks": wrapped,
            "pad_x": pad_x,
            "pad_y": pad_y,
            "radius": radius,
            "overlap": overlap,
            "edge_snap": edge_snap,
            "block_gap": block_gap,
            "line_box_h": line_box_h,
            "width": max(widths, default=0),
            "height": total_h,
            "orphaned": orphaned,
        }
        if (
            total_h <= max_height
            and all(width <= max_box_width for width in widths)
            and not orphaned
        ):
            return fitted
    return fitted or {
        "font": tiktok_box_font(minimum),
        "font_size": minimum,
        "blocks": [],
        "pad_x": pad_x,
        "pad_y": pad_y,
        "radius": radius,
        "overlap": overlap,
        "edge_snap": edge_snap,
        "block_gap": block_gap,
        "line_box_h": minimum + pad_y * 2,
        "width": 0,
        "height": 0,
        "orphaned": False,
    }


def choose_tiktok_box_y(
    preferred_y: int,
    block_w: int,
    block_h: int,
    slide: dict,
    *,
    prefer_preferred: bool = False,
) -> int:
    """Place boxed text in the reference's upper-half band while honoring avoid boxes."""
    safe_top = round(H * TIKTOK_BOX_SAFE_TOP_RATIO)
    safe_bottom = round(H * 0.78)
    avoid_gap = max(TEXT_AVOID_GAP, round(W * 0.04))

    def clamp(y: int) -> int:
        if block_h >= safe_bottom - safe_top:
            return safe_top
        return max(safe_top, min(round(y), safe_bottom - block_h))

    position = requested_text_position(slide)
    regions = slide_avoid_regions(slide)
    candidates: list[int] = []

    def add(y: int) -> None:
        candidate = clamp(y)
        if candidate not in candidates:
            candidates.append(candidate)

    if position == "upper":
        add(safe_top)
    elif position == "lower":
        add(safe_bottom - block_h)
    elif position == "center":
        add(safe_top + (safe_bottom - safe_top - block_h) // 2)
    elif position in {"above", "below"} and regions:
        for region in regions:
            if position == "above":
                add(region[1] - avoid_gap - block_h)
            else:
                add(region[1] + region[3] + avoid_gap)

    if prefer_preferred:
        add(preferred_y)
    if regions:
        for region in sorted(regions, key=lambda item: item[1]):
            add(region[1] - avoid_gap - block_h)
        for region in sorted(regions, key=lambda item: item[1] + item[3]):
            add(region[1] + region[3] + avoid_gap)
    if not prefer_preferred:
        add(preferred_y)
    add(safe_top)

    for y in candidates:
        candidate_rect = text_rect(W // 2, y, block_w, block_h)
        if not any(rects_intersect(candidate_rect, region) for region in regions):
            return y
    return clamp(preferred_y)


def tiktok_box_preferred_y(slide: dict, layout: dict) -> tuple[int, bool]:
    """Return the preferred top and whether a short cover owns that priority."""
    is_cover = slide.get("role") == "cover"
    line_count = sum(len(lines) for lines in layout.get("blocks", []))
    auto_position = requested_text_position(slide) == "auto"
    if is_cover and auto_position and 1 <= line_count <= 3:
        # Short native hooks should sit around the upper-third axis, not drift
        # to the visual center just because that position happens to be clear.
        return round(H / 3 - layout.get("height", 0) / 2), True
    preferred_top_ratio = max(0.12, TIKTOK_BOX_SAFE_TOP_RATIO)
    return round(H * preferred_top_ratio), False


def draw_smooth_tiktok_box_background(
    canvas: Image.Image,
    placements: list[tuple[int, str, int, int, int]],
    line_box_h: int,
    radius: int,
) -> None:
    """Composite one antialiased mask with rounded outer and inner corners."""
    if not placements:
        return
    scale = TIKTOK_BOX_MASK_SCALE
    margin = 2
    left = max(0, min(item[2] for item in placements) - margin)
    top = max(0, min(item[3] for item in placements) - margin)
    right = min(canvas.width, max(item[2] + item[4] for item in placements) + margin)
    bottom = min(canvas.height, max(item[3] + line_box_h for item in placements) + margin)
    mask = Image.new("L", ((right - left) * scale, (bottom - top) * scale), 0)
    mask_draw = ImageDraw.Draw(mask)

    def scaled_box(x: int, box_y: int, box_w: int) -> list[int]:
        return [
            (x - left) * scale,
            (box_y - top) * scale,
            (x + box_w - left) * scale,
            (box_y + line_box_h - top) * scale,
        ]

    for _, _, x, line_y, box_w in placements:
        mask_draw.rounded_rectangle(
            scaled_box(x, line_y, box_w),
            radius=radius * scale,
            fill=255,
        )

    def fill_inverse_corner(
        corner_x: int,
        corner_y: int,
        corner_radius: int,
        quadrant: str,
    ) -> None:
        """Round a concave step by adding the area outside a quarter circle."""
        r = corner_radius * scale
        x = (corner_x - left) * scale
        y = (corner_y - top) * scale
        if quadrant == "top_left":
            square = [x - r, y - r, x, y]
            circle = [x - 2 * r, y - 2 * r, x, y]
            angles = (0, 90)
        elif quadrant == "top_right":
            square = [x, y - r, x + r, y]
            circle = [x, y - 2 * r, x + 2 * r, y]
            angles = (90, 180)
        elif quadrant == "bottom_left":
            square = [x - r, y, x, y + r]
            circle = [x - 2 * r, y, x, y + 2 * r]
            angles = (270, 360)
        else:  # bottom_right
            square = [x, y, x + r, y + r]
            circle = [x, y, x + 2 * r, y + 2 * r]
            angles = (180, 270)
        mask_draw.rectangle(square, fill=255)
        mask_draw.pieslice(circle, start=angles[0], end=angles[1], fill=0)

    # Equal-width lines become one uninterrupted pill. Width changes receive
    # inverse-radius joins so both sides of every step are curved; a plain union
    # of rounded rectangles would leave these concave corners at a sharp 90°.
    for previous, current in zip(placements, placements[1:]):
        previous_block, _, previous_x, previous_y, previous_w = previous
        current_block, _, current_x, current_y, current_w = current
        previous_bottom = previous_y + line_box_h
        overlap = previous_bottom - current_y
        if previous_block != current_block or overlap <= 0:
            continue
        previous_right = previous_x + previous_w
        current_right = current_x + current_w
        if (previous_x, previous_right) == (current_x, current_right):
            mask_draw.rectangle(
                [
                    (current_x - left) * scale,
                    (current_y - top) * scale,
                    (current_x + current_w - left) * scale,
                    (previous_bottom - top) * scale,
                ],
                fill=255,
            )
            continue

        if current_x < previous_x:
            inner_radius = min(radius, overlap, previous_x - current_x)
            fill_inverse_corner(previous_x, current_y, inner_radius, "top_left")
        elif current_x > previous_x:
            inner_radius = min(radius, overlap, current_x - previous_x)
            fill_inverse_corner(current_x, previous_bottom, inner_radius, "bottom_left")

        if current_right > previous_right:
            inner_radius = min(radius, overlap, current_right - previous_right)
            fill_inverse_corner(previous_right, current_y, inner_radius, "top_right")
        elif current_right < previous_right:
            inner_radius = min(radius, overlap, previous_right - current_right)
            fill_inverse_corner(current_right, previous_bottom, inner_radius, "bottom_right")

    mask = mask.resize((right - left, bottom - top), Image.Resampling.LANCZOS)
    white = (255, 255, 255, 255) if canvas.mode == "RGBA" else (255, 255, 255)
    canvas.paste(white, (left, top), mask)


def draw_tiktok_box_text(canvas: Image.Image, y: int, layout: dict, *, center_x: int = W // 2) -> int:
    """Draw each text block as one connected TikTok-style stepped mask."""
    draw = ImageDraw.Draw(canvas, "RGBA")
    fnt = layout["font"]
    pad_x = layout["pad_x"]
    radius = layout["radius"]
    overlap = layout["overlap"]
    edge_snap = layout.get("edge_snap", radius * 2)
    block_gap = layout["block_gap"]
    line_box_h = layout["line_box_h"]
    baseline_offset = fixed_baseline_offset(draw, fnt, line_box_h)
    cursor = y
    placements: list[tuple[int, str, int, int, int]] = []

    for block_index, lines in enumerate(layout["blocks"]):
        box_widths = [text_size(draw, line, fnt)[0] + pad_x * 2 for line in lines]
        box_widths = snap_close_tiktok_box_widths(box_widths, edge_snap)
        for line_index, (line, box_w) in enumerate(zip(lines, box_widths)):
            x = center_x - box_w // 2
            placements.append((block_index, line, x, cursor, box_w))
            if line_index < len(lines) - 1:
                cursor += line_box_h - overlap
            else:
                cursor += line_box_h
        if block_index < len(layout["blocks"]) - 1:
            cursor += block_gap

    draw_smooth_tiktok_box_background(canvas, placements, line_box_h, radius)
    draw = ImageDraw.Draw(canvas, "RGBA")

    for _, line, _, line_y, _ in placements:
        draw.text(
            (center_x, line_y + baseline_offset),
            line,
            font=fnt,
            fill=(0, 0, 0, 255),
            anchor="ms",
        )
    return cursor


def render_tiktok_box_slide(spec: dict, slide: dict, canvas: Image.Image) -> None:
    blocks = tiktok_box_text_blocks(spec, slide)
    if not blocks:
        return
    draw = ImageDraw.Draw(canvas, "RGBA")
    is_cover = slide.get("role") == "cover"
    try:
        text_size_scale = float(slide.get("text_size_scale", 1.0))
    except (TypeError, ValueError) as exc:
        raise ValueError("text_size_scale must be a number between 0.60 and 1.25") from exc
    if not 0.60 <= text_size_scale <= 1.25:
        raise ValueError("text_size_scale must be between 0.60 and 1.25")
    start = round(W * (0.073 if is_cover else 0.052) * text_size_scale)
    minimum = round(W * (0.043 if is_cover else 0.037) * text_size_scale)
    layout = tiktok_box_layout(
        draw,
        blocks,
        max_box_width=round(W * 0.87),
        max_height=round(W * 0.56),
        start=start,
        minimum=minimum,
    )
    preferred_y, prefer_preferred = tiktok_box_preferred_y(slide, layout)
    y = choose_tiktok_box_y(
        preferred_y,
        layout["width"],
        layout["height"],
        slide,
        prefer_preferred=prefer_preferred,
    )
    draw_tiktok_box_text(canvas, y, layout)


def native_stroked_layout(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    stroke_width: int,
) -> tuple[object, list[str], int, int, int]:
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
    block_w = max((text_size(draw, line, fnt)[0] + 2 * stroke_width for line in lines), default=0)
    block_h = len(lines) * line_h
    return fnt, lines, line_h, block_w, block_h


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
    fnt, lines, line_h, _, _ = native_stroked_layout(draw, text, max_width, max_height, start, minimum, stroke_width)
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


def scaled_text_width(draw: ImageDraw.ImageDraw, text: str, fnt, x_scale: float) -> int:
    return round(text_size(draw, text, fnt)[0] * x_scale)


def wrap_lines_scaled(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int, x_scale: float) -> list[str]:
    lines: list[str] = []
    for para in str(text).splitlines() or [""]:
        words = para.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            test = f"{current} {word}"
            if scaled_text_width(draw, test, fnt, x_scale) <= max_width:
                current = test
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def fit_font_scaled(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    *,
    stroke_width: int,
    x_scale: float,
    line_height: float = 1.04,
) -> tuple[object, list[str], int]:
    for size in range(start, minimum - 1, -2):
        fnt = native_font(size, bold=True)
        lines = wrap_lines_scaled(draw, text, fnt, max_width, x_scale)
        line_h = fixed_stroked_line_advance(
            draw,
            fnt,
            stroke_width=stroke_width,
            line_height=line_height,
        )
        total_h = len(lines) * line_h
        if total_h <= max_height and all(scaled_text_width(draw, line, fnt, x_scale) <= max_width for line in lines):
            return fnt, lines, line_h
    fnt = native_font(minimum, bold=True)
    return (
        fnt,
        wrap_lines_scaled(draw, text, fnt, max_width, x_scale),
        fixed_stroked_line_advance(
            draw,
            fnt,
            stroke_width=stroke_width,
            line_height=line_height,
        ),
    )


def tiktok_text_layout(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    *,
    stroke_width: int,
    x_scale: float,
    line_height: float,
) -> tuple[object, list[str], int, int, int]:
    fnt, lines, line_h = fit_font_scaled(
        draw,
        text,
        max_width=max_width,
        max_height=max_height,
        start=start,
        minimum=minimum,
        stroke_width=stroke_width,
        x_scale=x_scale,
        line_height=line_height,
    )
    block_w = max(
        (round((text_size(draw, line, fnt)[0] + 24 + 2 * stroke_width) * x_scale) for line in lines),
        default=0,
    )
    block_h = len(lines) * line_h
    return fnt, lines, line_h, block_w, block_h


def draw_scaled_stroked_line(
    base: Image.Image,
    center_x: int,
    slot_y: int,
    line: str,
    fnt,
    *,
    fill: tuple[int, int, int],
    stroke_width: int,
    stroke_fill: tuple[int, int, int],
    x_scale: float,
    line_advance: int,
) -> None:
    draw = ImageDraw.Draw(base)
    bbox = draw.textbbox(
        (0, 0),
        line,
        font=fnt,
        stroke_width=stroke_width,
        anchor="ls",
    )
    pad = max(4, stroke_width + 2)
    w = bbox[2] - bbox[0] + 2 * pad
    h = bbox[3] - bbox[1] + 2 * pad
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.text(
        (pad - bbox[0], pad - bbox[1]),
        line,
        font=fnt,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=stroke_fill,
        anchor="ls",
    )
    if x_scale != 1:
        layer = layer.resize((round(layer.width * x_scale), layer.height), Image.Resampling.BICUBIC)
    baseline_y = slot_y + fixed_baseline_offset(
        draw,
        fnt,
        line_advance,
        stroke_width=stroke_width,
    )
    layer_baseline = pad - bbox[1]
    base.alpha_composite(
        layer,
        (center_x - layer.width // 2, baseline_y - layer_baseline),
    )


def draw_tiktok_text_block(
    canvas: Image.Image,
    y: int,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    *,
    fill: tuple[int, int, int] = (255, 255, 255),
    stroke_width: int = 3,
    x_scale: float = 0.92,
    center_x: int = W // 2,
    line_height: float = 1.02,
) -> int:
    draw = ImageDraw.Draw(canvas, "RGBA")
    fnt, lines, line_h, _, _ = tiktok_text_layout(
        draw,
        text,
        max_width=max_width,
        max_height=max_height,
        start=start,
        minimum=minimum,
        stroke_width=stroke_width,
        x_scale=x_scale,
        line_height=line_height,
    )
    cursor = y
    for line in lines:
        draw_scaled_stroked_line(
            canvas,
            center_x,
            cursor,
            line,
            fnt,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=(0, 0, 0),
            x_scale=x_scale,
            line_advance=line_h,
        )
        cursor += line_h
    return cursor


def place_tiktok_text_block(
    canvas: Image.Image,
    preferred_y: int,
    text: str,
    max_width: int,
    max_height: int,
    start: int,
    minimum: int,
    slide: dict,
    *,
    fill: tuple[int, int, int] = (255, 255, 255),
    stroke_width: int = 3,
    x_scale: float = 0.92,
    center_x: int = W // 2,
    line_height: float = 1.02,
    default_position: str = "auto",
) -> int:
    draw = ImageDraw.Draw(canvas, "RGBA")
    _, _, _, block_w, block_h = tiktok_text_layout(
        draw,
        text,
        max_width=max_width,
        max_height=max_height,
        start=start,
        minimum=minimum,
        stroke_width=stroke_width,
        x_scale=x_scale,
        line_height=line_height,
    )
    y = choose_text_y(preferred_y, block_w, block_h, slide, center_x=center_x, default_position=default_position)
    return draw_tiktok_text_block(
        canvas,
        y,
        text,
        max_width,
        max_height,
        start,
        minimum,
        fill=fill,
        stroke_width=stroke_width,
        x_scale=x_scale,
        center_x=center_x,
        line_height=line_height,
    )


def render_tiktok_slide(spec: dict, slide: dict, canvas: Image.Image, image_path: Path | None) -> None:
    if slide["role"] == "cover":
        text = slide.get("text", spec["cover_text"])
        place_tiktok_text_block(canvas, 220, text, W - 160, 450, 62, 40, slide, stroke_width=3, x_scale=0.91)
        return

    if slide["role"] == "cta":
        headline = slide.get("headline", "save this")
        body = slide.get("text", spec.get("final_cta", ""))
        y = 1040 if image_path else 360
    else:
        headline = slide.get("headline") or slide.get("text", "")
        body = slide.get("text", "")
        y = 280 if slide["slide"] % 2 else 330

    draw = ImageDraw.Draw(canvas, "RGBA")
    headline_layout = tiktok_text_layout(
        draw,
        headline,
        max_width=W - 190,
        max_height=170,
        start=48,
        minimum=32,
        stroke_width=3,
        x_scale=0.92,
        line_height=1.02,
    )
    body_max_height = 360 if slide["role"] != "cta" else 300
    body_layout = tiktok_text_layout(
        draw,
        body,
        max_width=W - 190,
        max_height=body_max_height,
        start=38,
        minimum=27,
        stroke_width=2,
        x_scale=0.92,
        line_height=1.04,
    ) if body else None
    gap = 26 if body else 0
    block_w = max(headline_layout[3], body_layout[3] if body_layout else 0)
    block_h = headline_layout[4] + gap + (body_layout[4] if body_layout else 0)
    y = choose_text_y(y, block_w, block_h, slide)

    y = draw_tiktok_text_block(
        canvas,
        y,
        headline,
        W - 190,
        170,
        48,
        32,
        fill=(255, 248, 191),
        stroke_width=3,
        x_scale=0.92,
    )
    if body:
        draw_tiktok_text_block(
            canvas,
            y + gap,
            body,
            W - 190,
            body_max_height,
            38,
            27,
            fill=(255, 255, 255),
            stroke_width=2,
            x_scale=0.92,
            line_height=1.04,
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


def native_photo_bg(
    image_path: Path | None,
    palette: dict,
    seed: int,
    photo_filter: dict[str, object] | None = None,
) -> Image.Image:
    if image_path:
        normalized_filter = normalize_photo_filter_policy(photo_filter)
        img = crop_cover(image_path, normalized_filter)
        if normalized_filter["preset"] != "none":
            return img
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


def slide_float(slide: dict, key: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(slide.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size[0] - 1, size[1] - 1],
        radius=radius,
        fill=255,
    )
    return mask


def render_phone_mockup_slide(
    spec: dict,
    slide: dict,
    out_path: Path,
    screenshot_path: Path,
    background_path: Path | None,
    seed: int,
    text_mode: str,
    photo_filter: dict[str, object] | None = None,
) -> None:
    """Place a real app screenshot in a reusable stylized phone over scenery."""
    palette = PALETTES[seed % len(PALETTES)]
    background = native_photo_bg(background_path, palette, seed, photo_filter)
    background = ImageEnhance.Color(background).enhance(0.82)
    background = ImageEnhance.Contrast(background).enhance(0.94)
    background = background.filter(ImageFilter.GaussianBlur(1.6)).convert("RGBA")
    background.alpha_composite(Image.new("RGBA", (W, H), (12, 26, 21, 42)))

    screenshot = Image.open(screenshot_path)
    screenshot = ImageOps.exif_transpose(screenshot).convert("RGBA")
    scale = slide_float(slide, "phone_scale", 1.0, 0.72, 1.08)
    max_phone_w = round(640 * scale)
    max_phone_h = round(1360 * scale)
    frame_x = round(15 * scale)
    frame_y = round(18 * scale)
    frame_bottom = round(20 * scale)
    screen_w = max_phone_w - frame_x * 2
    screen_h = round(screen_w * screenshot.height / screenshot.width)
    max_screen_h = max_phone_h - frame_y - frame_bottom
    if screen_h > max_screen_h:
        screen_h = max_screen_h
        screen_w = round(screen_h * screenshot.width / screenshot.height)

    phone_w = screen_w + frame_x * 2
    phone_h = screen_h + frame_y + frame_bottom
    phone = Image.new("RGBA", (phone_w, phone_h), (0, 0, 0, 0))
    phone_draw = ImageDraw.Draw(phone, "RGBA")
    outer_radius = max(42, round(68 * scale))
    phone_draw.rounded_rectangle(
        [0, 0, phone_w - 1, phone_h - 1],
        radius=outer_radius,
        fill=(20, 29, 25, 255),
        outline=(239, 235, 220, 220),
        width=max(2, round(3 * scale)),
    )

    screenshot = screenshot.resize((screen_w, screen_h), Image.Resampling.LANCZOS)
    screen_radius = max(32, round(50 * scale))
    phone.alpha_composite(
        Image.composite(
            screenshot,
            Image.new("RGBA", screenshot.size, (0, 0, 0, 0)),
            rounded_mask(screenshot.size, screen_radius),
        ),
        (frame_x, frame_y),
    )
    phone_draw.rounded_rectangle(
        [frame_x, frame_y, frame_x + screen_w - 1, frame_y + screen_h - 1],
        radius=screen_radius,
        outline=(255, 255, 255, 92),
        width=max(1, round(2 * scale)),
    )

    rotation = slide_float(slide, "phone_rotation", -3.0, -10.0, 10.0)
    phone = phone.rotate(rotation, resample=Image.Resampling.BICUBIC, expand=True)
    x = (W - phone.width) // 2
    offset_y = round(slide_float(slide, "phone_offset_y", 0.0, -360.0, 360.0))
    y = (H - phone.height) // 2 + offset_y

    shadow_alpha = ImageOps.expand(phone.getchannel("A"), border=52, fill=0)
    shadow_alpha = shadow_alpha.filter(ImageFilter.GaussianBlur(30))
    shadow_alpha = shadow_alpha.point(lambda value: round(value * 0.68))
    shadow = Image.new("RGBA", shadow_alpha.size, (0, 0, 0, 0))
    shadow.putalpha(shadow_alpha)
    background.alpha_composite(shadow, (x - 34, y - 25))
    background.alpha_composite(phone, (x, y))

    if slide.get("headline") or slide.get("text") or slide.get("text_blocks"):
        if text_mode == "tiktok-box":
            render_tiktok_box_slide(spec, slide, background)
        else:
            render_tiktok_slide(spec, slide, background, background_path)
    background.convert("RGB").save(out_path, "PNG", optimize=True)


def render_native_slide(
    spec: dict,
    slide: dict,
    out_path: Path,
    image_path: Path | None,
    seed: int,
    text_mode: str = "stroked",
    photo_filter: dict[str, object] | None = None,
) -> None:
    palette = PALETTES[seed % len(PALETTES)]
    img = native_photo_bg(image_path, palette, seed, photo_filter)
    canvas = img.convert("RGBA")
    draw = ImageDraw.Draw(canvas, "RGBA")

    if text_mode == "tiktok":
        render_tiktok_slide(spec, slide, canvas, image_path)
        canvas.convert("RGB").save(out_path, "PNG", optimize=True)
        return

    if text_mode == "tiktok-box":
        render_tiktok_box_slide(spec, slide, canvas)
        canvas.convert("RGB").save(out_path, "PNG", optimize=True)
        return

    if slide["role"] == "cover":
        text = slide.get("text", spec["cover_text"])
        _, _, _, block_w, block_h = native_stroked_layout(draw, text, W - 160, 500, 62, 38, 5)
        y = choose_text_y(230, block_w, block_h, slide)
        draw_native_stroked_text(draw, y, text, W - 160, 500, 62, 38, stroke_width=5)
    elif slide["role"] == "cta":
        text = f"{slide.get('headline', 'Make scrolling harder')}\n{slide.get('text', spec.get('final_cta', ''))}"
        y = 260 if not image_path else 1040
        if text_mode == "stickers":
            _, _, _, block_w, block_h = native_sticker_layout(draw, text, W - 360, 560, 40, 26)
            y = choose_text_y(y, block_w, block_h, slide)
            draw_native_sticker_text(draw, y, text, W - 360, 560, 40, 26)
        else:
            _, _, _, block_w, block_h = native_stroked_layout(draw, text, W - 170, 560, 42, 28, 4)
            y = choose_text_y(y, block_w, block_h, slide)
            draw_native_stroked_text(draw, y, text, W - 170, 560, 42, 28, stroke_width=4)
    else:
        text = f"{slide.get('headline') or slide.get('text', '')}\n{slide.get('text', '')}".strip()
        y = 230 if slide["slide"] % 2 else 300
        if text_mode == "stickers":
            _, _, _, block_w, block_h = native_sticker_layout(draw, text, W - 360, 620, 40, 26)
            y = choose_text_y(y, block_w, block_h, slide)
            draw_native_sticker_text(draw, y, text, W - 360, 620, 40, 26)
        else:
            _, _, _, block_w, block_h = native_stroked_layout(draw, text, W - 170, 620, 42, 28, 4)
            y = choose_text_y(y, block_w, block_h, slide)
            draw_native_stroked_text(draw, y, text, W - 170, 620, 42, 28, stroke_width=4)

    # No baked-in counter: TikTok adds carousel UI natively.
    canvas.convert("RGB").save(out_path, "PNG", optimize=True)


def render_editorial_slide(
    spec: dict,
    slide: dict,
    out_path: Path,
    image_path: Path | None,
    seed: int,
    photo_filter: dict[str, object] | None = None,
) -> None:
    palette = PALETTES[seed % len(PALETTES)]
    if image_path:
        img = soften_photo(crop_cover(image_path, photo_filter), palette)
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


def render_slide(
    spec: dict,
    slide: dict,
    out_path: Path,
    image_path: Path | None,
    seed: int,
    style: str,
    native_text_mode: str,
    photo_filter: dict[str, object] | None = None,
) -> None:
    if style == "native":
        render_native_slide(spec, slide, out_path, image_path, seed, native_text_mode, photo_filter)
    else:
        render_editorial_slide(spec, slide, out_path, image_path, seed, photo_filter)


def image_files(path: Path | None) -> list[Path]:
    if not path or not path.exists():
        return []
    exts = {".jpg", ".jpeg", ".png", ".webp"}
    return sorted(p for p in path.rglob("*") if p.suffix.lower() in exts)


def photo_words(value: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9]+", value.lower()) if len(word) > 2}


def spec_photo_words(spec: dict) -> set[str]:
    values = [
        spec.get("title", ""),
        spec.get("target_theme", ""),
        spec.get("photo_theme", ""),
        spec.get("photo_scene", ""),
    ]
    values.extend(slide.get("visual_direction", "") for slide in spec.get("slides", []))
    return photo_words(" ".join(str(value) for value in values))


def photo_set_affinity(spec_words: set[str], set_path: Path) -> int:
    """Soft theme affinity; direct folder-name matches outweigh mood families."""
    set_words = photo_words(" ".join(set_path.parts))
    score = len(spec_words & set_words) * 8
    travel_signals = {"travel", "income", "freedom", "retirement", "wealth", "vacation", "trip", "scenery"}
    travel_sets = {"travel", "scenery", "city", "beach", "airport", "hotel", "vacation", "attractions"}
    ordinary_signals = {"ordinary", "budget", "saving", "debt", "family", "parent", "kid", "habit", "spending", "grocery", "shopping", "routine"}
    ordinary_sets = {"ordinary", "park", "library", "grocery", "store", "home", "errands", "daily", "neighborhood"}
    if spec_words & travel_signals and set_words & travel_sets:
        score += 5
    if spec_words & ordinary_signals and set_words & ordinary_sets:
        score += 5
    return score


def cohesive_image_pool(spec: dict, paths: list[Path], required: int, seed: int) -> tuple[list[Path], str | None]:
    """Put one theme/location set first, then retain other images as soft fallback."""
    if not paths:
        return [], None
    buckets: dict[Path, list[Path]] = {}
    for path in paths:
        buckets.setdefault(path.parent, []).append(path)

    # A production spec may bind a carousel to one reviewed scene set. Honor
    # that exact leaf folder before applying soft thematic affinity; date-like
    # folder names otherwise collapse to the same generic words and can tie.
    requested_scene = str(spec.get("photo_scene") or "").strip()
    if requested_scene:
        exact = [
            (parent, sorted(items))
            for parent, items in buckets.items()
            if parent.name == requested_scene
        ]
        if exact:
            exact.sort(key=lambda item: str(item[0]))
            parent, selected = exact[0]
            fallback = [path for path in paths if path.parent != parent]
            return selected + fallback, parent.name
    if len(buckets) == 1:
        parent, selected = next(iter(buckets.items()))
        return sorted(selected), parent.name

    words = spec_photo_words(spec)
    scored = [
        (photo_set_affinity(words, parent), len(items), str(parent), parent, sorted(items))
        for parent, items in buckets.items()
    ]
    best_score = max(item[0] for item in scored)
    candidates = [item for item in scored if item[0] == best_score]
    if best_score == 0:
        full_sets = [item for item in candidates if item[1] >= required]
        if full_sets:
            candidates = full_sets
    candidates.sort(key=lambda item: item[2])
    chosen = candidates[seed % len(candidates)]
    _, _, _, parent, selected = chosen
    rotation = seed % len(selected)
    selected = selected[rotation:] + selected[:rotation]
    fallback = [path for path in paths if path.parent != parent]
    return selected + fallback, parent.name


def hooks_for_scene(hook_bank: list[Path], scene_set: str | None) -> list[Path]:
    if not scene_set:
        return hook_bank
    matched = [path for path in hook_bank if path.parent.name == scene_set]
    return matched or hook_bank


def interleave_by_parent(paths: list[Path]) -> list[Path]:
    buckets: dict[Path, list[Path]] = {}
    for path in paths:
        buckets.setdefault(path.parent, []).append(path)
    ordered_buckets = [buckets[parent] for parent in sorted(buckets)]
    interleaved: list[Path] = []
    while ordered_buckets:
        next_round = []
        for bucket in ordered_buckets:
            interleaved.append(bucket.pop(0))
            if bucket:
                next_round.append(bucket)
        ordered_buckets = next_round
    return interleaved


def stable_seed(value: str) -> int:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def choose_image(slide: dict, hook_bank: list[Path], body_bank: list[Path], hook_offset: int, body_offset: int) -> Path | None:
    if slide["role"] == "cover" and hook_bank:
        return hook_bank[hook_offset % len(hook_bank)]
    if body_bank:
        return body_bank[(body_offset + slide["slide"] - 1) % len(body_bank)]
    if hook_bank:
        return hook_bank[(hook_offset + slide["slide"] - 1) % len(hook_bank)]
    return None


def explicit_slide_image(slide: dict) -> Path | None:
    value = slide.get("image_path")
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = REPO_ROOT / path
    if not path.is_file():
        c.fail(
            f"Slide {slide.get('slide')} image not found: {value}",
            code="not_found",
            image_path=str(value),
        )
    return path


def explicit_slide_background(slide: dict) -> Path | None:
    value = slide.get("background_image_path")
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = REPO_ROOT / path
    if not path.is_file():
        c.fail(
            f"Slide {slide.get('slide')} background image not found: {value}",
            code="not_found",
            background_image_path=str(value),
        )
    return path


def contact_sheet(slide_paths: list[Path], out_path: Path) -> None:
    thumb_w = 216
    thumb_h = round(thumb_w * H / W)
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
            f"- **Generation prompt**: vertical {CANVAS_ASPECT_RATIO} faceless motivational lifestyle photo, {base}, no visible face as the subject, no text in the image, no logo, clean Pinterest aesthetic, muted neutral palette, realistic iPhone/photo look, not glossy stock photography.",
            "",
        ])
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def render_spec(
    spec_path: Path,
    out_root: Path,
    hook_bank: list[Path],
    body_bank: list[Path],
    style: str,
    native_text_mode: str,
    skip_zips: bool,
    cohesive_photo_sets: bool = False,
    photo_filter: dict[str, object] | None = None,
) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    try:
        validate_account_carousel_copy(spec, spec_path)
    except ValueError as exc:
        c.fail(str(exc), code="bad_config")
    deck_dir = out_root / spec_path.stem
    deck_dir.mkdir(parents=True, exist_ok=True)
    slide_paths = []
    selected_images = []
    seed = stable_seed(spec.get("title", spec_path.stem))
    scene_set = None
    if cohesive_photo_sets:
        required_body_images = sum(1 for slide in spec.get("slides", []) if slide.get("role") != "cover")
        body_bank, scene_set = cohesive_image_pool(spec, body_bank, required_body_images, seed)
        hook_bank = hooks_for_scene(hook_bank, scene_set)
    # Hook offsets are assigned by manual pack order so covers rotate predictably across a batch.
    hook_offset = int(spec.get("hook_image_offset", 0)) % max(len(hook_bank), 1)
    body_offset = 0 if cohesive_photo_sets else (seed + int(spec.get("body_image_offset", 0))) % max(len(body_bank), 1)
    for slide in spec["slides"]:
        out_path = deck_dir / f"slide_{slide['slide']:02d}.png"
        image_path = explicit_slide_image(slide) or choose_image(slide, hook_bank, body_bank, hook_offset, body_offset)
        treatment = str(slide.get("image_treatment") or "").strip().lower()
        background_path = explicit_slide_background(slide)
        if treatment == "phone_mockup":
            if not image_path:
                c.fail(
                    f"Slide {slide.get('slide')} phone mockup needs an image_path screenshot.",
                    code="bad_input",
                )
            if background_path is None:
                background_path = choose_image(slide, hook_bank, body_bank, hook_offset, body_offset)
            render_phone_mockup_slide(
                spec,
                slide,
                out_path,
                image_path,
                background_path,
                seed + slide["slide"],
                native_text_mode,
                photo_filter,
            )
        else:
            render_slide(
                spec,
                slide,
                out_path,
                image_path,
                seed + slide["slide"],
                style,
                native_text_mode,
                photo_filter,
            )
        slide_paths.append(out_path)
        selected_images.append({
            "slide": slide["slide"],
            "role": slide.get("role"),
            "image": rel(image_path) if image_path else None,
            "background_image": rel(background_path) if background_path else None,
            "image_treatment": treatment or None,
        })

    caption_path = deck_dir / "caption.txt"
    try:
        caption_policy.write_account_caption(
            spec.get("caption", ""),
            caption_path,
            repo_root=REPO_ROOT,
        )
    except caption_policy.CaptionPolicyError as exc:
        c.fail(str(exc), code="bad_config")
    prompt_path = write_image_prompt_sheet(spec, deck_dir)
    slides_zip = None if skip_zips else zip_entries(
        deck_dir / "slides.zip",
        [(path, path.name) for path in slide_paths],
    )
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_spec": rel(spec_path),
        "title": spec.get("title"),
        "style": style,
        "native_text_mode": native_text_mode if style == "native" else None,
        "text_preset": TIKTOK_BOX_PRESET if style == "native" and native_text_mode == "tiktok-box" else None,
        "font_family": TIKTOK_SANS_FAMILY,
        "canvas_width": W,
        "canvas_height": H,
        "aspect_ratio": CANVAS_ASPECT_RATIO,
        "text_safe_top_ratio": TIKTOK_BOX_SAFE_TOP_RATIO if style == "native" and native_text_mode == "tiktok-box" else None,
        "cohesive_photo_sets": cohesive_photo_sets,
        "photo_scene_set": scene_set,
        "photo_filter": normalize_photo_filter_policy(photo_filter),
        "caption": rel(caption_path),
        "image_prompts": rel(prompt_path),
        "slides": [rel(path) for path in slide_paths],
        "selected_images": selected_images,
        "slides_zip": rel(slides_zip) if slides_zip else None,
        "postiz_note": "Review these files, then schedule as a Postiz draft only. Do not pass --live unless explicitly approved.",
    }
    manifest_path = deck_dir / "render-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    content_manifest_path = deck_dir / cm.DEFAULT_NAME
    cm.write_manifest(content_manifest_path, cm.build_manifest(deck_dir))
    contact_sheet(slide_paths, deck_dir / "preview-contact-sheet.png")
    return {
        "title": spec.get("title"),
        "output_dir": rel(deck_dir),
        "slides": [rel(path) for path in slide_paths],
        "slides_zip": rel(slides_zip) if slides_zip else None,
        "caption": rel(caption_path),
        "image_prompts": rel(prompt_path),
        "preview": rel(deck_dir / "preview-contact-sheet.png"),
        "content_manifest": rel(content_manifest_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Render carousel specs to account-sized TikTok PNGs.")
    parser.add_argument("--spec", help="Single carousel JSON spec.")
    parser.add_argument("--in-dir", help="Directory of carousel JSON specs.")
    parser.add_argument("--out-root", help="Output root. Defaults to workspace/accounts/blob/production/ready/YYYY-MM-DD.")
    parser.add_argument("--hook-bank", help="Optional local image bank for cover/hook slides.")
    parser.add_argument("--image-bank", help="Optional local image bank for body/CTA slides.")
    parser.add_argument("--style", choices=["native", "editorial"], default="native", help="native = basic TikTok text overlays on photos; editorial = branded template.")
    parser.add_argument(
        "--photo-filter",
        choices=["auto", "none", CINEFILM_50_PRESET, CINEFILM_50_LEGACY_PRESET],
        default="auto",
        help="Account-configured by default; Cinefilm preset emulates TikTok Cinefilm at 50% before overlays.",
    )
    parser.add_argument("--native-text-mode", choices=["stroked", "stickers", "tiktok", "tiktok-box"], default="tiktok", help="Native overlay treatment. `tiktok-box` matches TikTok's opaque stepped white text boxes; `tiktok` uses yellow headers with white body text; `stroked` and `stickers` retain the older treatments.")
    parser.add_argument("--require-images", action="store_true", help="Fail if no photo-bank images are found.")
    parser.add_argument("--limit", type=int, help="Limit number of decks rendered from --in-dir.")
    parser.add_argument("--skip-zips", action="store_true", help="Skip per-deck and batch zip files; useful when exporting slides directly to Photos.")
    parser.add_argument("--cohesive-photo-sets", action="store_true", help="Prefer one leaf photo-bank folder per carousel, with other folders used only as fallback.")
    parser.add_argument("--aspect-ratio", choices=["auto", "9:16", "3:4"], default="auto", help="Output canvas. Auto reads the owning account policy and otherwise uses 9:16.")
    parser.add_argument("--text-safe-top-ratio", type=float, help="Minimum top margin for TikTok-box text as a fraction of canvas height.")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args()
    c.set_tool("blob_render_carousel")

    if not args.spec and not args.in_dir:
        c.fail("Pass --spec or --in-dir.", code="bad_input", exit_code=2)

    out_root = Path(args.out_root) if args.out_root else DEFAULT_OUT_ROOT / args.date
    if not out_root.is_absolute():
        out_root = REPO_ROOT / out_root
    out_root.mkdir(parents=True, exist_ok=True)

    hook_bank = interleave_by_parent(image_files((REPO_ROOT / args.hook_bank) if args.hook_bank and not Path(args.hook_bank).is_absolute() else Path(args.hook_bank) if args.hook_bank else None))
    body_bank = image_files((REPO_ROOT / args.image_bank) if args.image_bank and not Path(args.image_bank).is_absolute() else Path(args.image_bank) if args.image_bank else None)
    if args.require_images and not (hook_bank or body_bank):
        c.fail(
            "No image-bank photos found. Add images to workspace/accounts/blob/production/photo-banks/hooks or lifestyle, or omit --require-images for a layout-only test render.",
            code="missing_photo_bank",
        )

    if args.spec:
        spec_paths = [Path(args.spec)]
    else:
        in_dir = Path(args.in_dir)
        if not in_dir.is_absolute():
            in_dir = REPO_ROOT / in_dir
        spec_paths = sorted(
            p for p in in_dir.glob("*.json")
            if not p.name.endswith("manifest.json")
        )
    spec_paths = [p if p.is_absolute() else REPO_ROOT / p for p in spec_paths]
    if args.limit:
        spec_paths = spec_paths[: args.limit]
    if not spec_paths:
        c.fail("No carousel JSON specs found.", code="not_found")

    try:
        render_policy = account_render_policy(spec_paths)
        aspect_ratio = render_policy["aspect_ratio"] if args.aspect_ratio == "auto" else args.aspect_ratio
        text_safe_top_ratio = (
            args.text_safe_top_ratio
            if args.text_safe_top_ratio is not None
            else render_policy["text_safe_top_ratio"]
        )
        photo_filter = render_policy["photo_filter"]
        if args.photo_filter != "auto":
            photo_filter = normalize_photo_filter_policy(
                None if args.photo_filter == "none" else {
                    "name": "Cinefilm",
                    "strength": 0.5,
                    "preset": args.photo_filter,
                }
            )
        configure_canvas(str(aspect_ratio), text_safe_top_ratio)
    except (TypeError, ValueError) as exc:
        c.fail(str(exc), code="bad_config")

    rendered = [
        render_spec(
            path,
            out_root,
            hook_bank,
            body_bank,
            args.style,
            args.native_text_mode,
            args.skip_zips,
            args.cohesive_photo_sets,
            photo_filter,
        )
        for path in spec_paths
    ]
    batch_entries: list[tuple[Path, str]] = []
    for item in rendered:
        deck_name = Path(item["output_dir"]).name
        for slide in item.get("slides", []):
            slide_path = REPO_ROOT / slide
            batch_entries.append((slide_path, f"{deck_name}/{slide_path.name}"))
    batch_slides_zip = None if args.skip_zips else zip_entries(out_root / "all-carousel-slides.zip", batch_entries) if batch_entries else None
    batch_manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "output_root": rel(out_root),
        "count": len(rendered),
        "style": args.style,
        "native_text_mode": args.native_text_mode if args.style == "native" else None,
        "text_preset": TIKTOK_BOX_PRESET if args.style == "native" and args.native_text_mode == "tiktok-box" else None,
        "font_family": TIKTOK_SANS_FAMILY,
        "canvas_width": W,
        "canvas_height": H,
        "aspect_ratio": CANVAS_ASPECT_RATIO,
        "text_safe_top_ratio": TIKTOK_BOX_SAFE_TOP_RATIO if args.style == "native" and args.native_text_mode == "tiktok-box" else None,
        "cohesive_photo_sets": args.cohesive_photo_sets,
        "hook_bank_count": len(hook_bank),
        "image_bank_count": len(body_bank),
        "batch_slides_zip": rel(batch_slides_zip) if batch_slides_zip else None,
        "rendered": rendered,
    }
    (out_root / "render-batch-manifest.json").write_text(
        json.dumps(batch_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    c.emit(batch_manifest)


if __name__ == "__main__":
    main()
