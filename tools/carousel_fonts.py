#!/usr/bin/env python3
"""Shared, deterministic typefaces for carousel rendering."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
TIKTOK_SANS_PATH = TOOLS_DIR / "assets" / "fonts" / "TikTokSans.ttf"
TIKTOK_SANS_FAMILY = "TikTok Sans"
TIKTOK_SANS_NAMED_WEIGHTS = {
    300: "Light",
    400: "Regular",
    500: "Medium",
    600: "SemiBold",
    700: "Bold",
    800: "ExtraBold",
    900: "Black",
}


@lru_cache(maxsize=256)
def tiktok_sans_font(size: int, weight: int = 400):
    """Load one named TikTok Sans instance from the bundled variable font."""
    from PIL import ImageFont

    if size <= 0:
        raise ValueError("Font size must be positive.")
    if weight not in TIKTOK_SANS_NAMED_WEIGHTS:
        supported = ", ".join(str(value) for value in TIKTOK_SANS_NAMED_WEIGHTS)
        raise ValueError(f"Unsupported TikTok Sans weight {weight}; choose one of: {supported}.")
    if not TIKTOK_SANS_PATH.exists():
        raise FileNotFoundError(f"Bundled TikTok Sans font is missing: {TIKTOK_SANS_PATH}")

    fnt = ImageFont.truetype(str(TIKTOK_SANS_PATH), size=size)
    style = TIKTOK_SANS_NAMED_WEIGHTS[weight]
    try:
        fnt.set_variation_by_name(style)
    except (AttributeError, OSError, ValueError) as exc:
        raise RuntimeError(f"Pillow could not select TikTok Sans {style}.") from exc
    return fnt
